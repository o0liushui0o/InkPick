from __future__ import annotations

import base64
import io
import json
import logging
import math
import os
import queue
import random
import re
import tempfile
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from PIL import Image, ImageDraw, ImageFont, ImageOps

import analyzer
import config
import db
from webdav import WebDAVClient, WebDAVError

logger = logging.getLogger(__name__)

# Waveshare 7.3" E Ink Spectra 6 (800x480 portrait 480x800), 4bpp:
# black=0, white=1, yellow=2, red=3, blue=5, green=6.  The palette file is
# ordered black, white, yellow, red, blue, green, so the mapping is positional.
CANVAS_WIDTH = 480
CANVAS_HEIGHT = 800
PHOTO_HEIGHT = 700
TEXT_HEIGHT = 100
BIN_BYTES = CANVAS_WIDTH * CANVAS_HEIGHT // 2  # 192000
E6_NIBBLES = (0, 1, 2, 3, 5, 6)
BIN_NAME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.bin$")
MAX_ATTEMPTS = 30
PALETTE_PATH = config.BASE_DIR / "data" / "spectra_7_3_6color_v2.json"

FRAME_DIR = config.DATA_DIR / "frame"
FRAME_BIN_DIR = FRAME_DIR / "bin"
FRAME_PREVIEW_DIR = FRAME_DIR / "previews"
FRAME_BIN_DIR.mkdir(parents=True, exist_ok=True)
FRAME_PREVIEW_DIR.mkdir(parents=True, exist_ok=True)

FONT_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]

CROP_SYSTEM_PROMPT = """你是电子相框的照片裁剪质检员。你只判断裁剪结果有没有“大问题”，不要追求完美构图。
通过（ok=true）：人物略偏、不居中、留白多一点少一点、背景一般、画面普通，只要主要人物和脸部完整，都通过。
不通过（ok=false）：主要人物只剩半张脸或半个头、人物脸部被明显切断、主要人物被裁掉、主体被严重切掉、画面严重变形。
如果画面没有人物，就按同样的宽松标准判断主要主体。
只返回严格 JSON，不要 markdown，不要额外解释：
{"ok": true 或 false, "reason": "简短中文原因", "crop": [x, y, w, h] 或 null}
crop 是基于原图的归一化坐标（0~1）：x,y 为左上角，w,h 为宽高；宽高比必须是 480:700。
只有在 ok=false 时才给出 crop，并保证重新裁剪后主要人物或主体完整。"""

CROP_USER_PROMPT = """附图是拼接图：左侧是原图缩略图，右侧是 480×700 的裁剪结果。请审核右侧裁剪。
只要没有大问题就通过，人物不居中、留白稍多、构图普通都算通过。只有人物只剩半张脸/半个头、主要人物被裁掉、主体被严重切断等大问题才不通过。
如果通过，返回 {"ok": true, "reason": "...", "crop": null}；如果不通过，返回 {"ok": false, "reason": "...", "crop": [x,y,w,h]}。"""


class FrameError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# 选片：复刻 InkTime render_daily_photo.choose_photos_for_today 的规则
# ---------------------------------------------------------------------------


def _md_to_day_of_year(md: str) -> Optional[int]:
    try:
        m, d = map(int, md.split("-"))
        if m < 1 or m > 12:
            return None
        days_before = [0, 0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
        return days_before[m] + d
    except Exception:
        return None


def _day_of_year_to_md(day: int) -> str:
    base = date(2001, 1, 1) + timedelta(days=day - 1)
    return f"{base.month:02d}-{base.day:02d}"


def _parse_date(value: Any) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except Exception:
        return None


def _burst_representatives(items: list[dict]) -> set[int]:
    """One candidate per burst group; ungrouped photos stay independent."""
    groups: dict[str, list[dict]] = {}
    reps: set[int] = set()
    for item in items:
        key = item.get("burst_group")
        if key:
            groups.setdefault(str(key), []).append(item)
        else:
            reps.add(int(item["id"]))
    for group in groups.values():
        if len(group) == 1:
            reps.add(int(group[0]["id"]))
            continue
        best = max(
            group,
            key=lambda p: (
                float(p.get("beauty_score") or 0.0),
                float(p.get("sharpness") or 0.0),
                float(p.get("memory_score") or 0.0),
                int(p.get("face_count") or 0),
                -int(p["id"]),
            ),
        )
        reps.add(int(best["id"]))
    return reps


def _photo_items() -> list[dict]:
    items: list[dict] = []
    for row in db.list_frame_candidates():
        try:
            d = date.fromisoformat(str(row.get("exif_date") or "")[:10])
        except Exception:
            continue
        try:
            memory = float(row.get("memory_score") if row.get("memory_score") is not None else -1.0)
        except Exception:
            memory = -1.0
        item = dict(row)
        item["id"] = int(item["id"])
        item["memory"] = memory
        item["displayed"] = bool(row.get("frame_displayed"))
        item["date"] = d.isoformat()
        item["md"] = f"{d.month:02d}-{d.day:02d}"
        items.append(item)
    return items


def _select_primary(
    items: list[dict],
    target: date,
    threshold: float,
    count: int,
    exclude_ids: Optional[set[int]] = None,
) -> tuple[list[dict], dict]:
    if not items:
        return [], {
            "target_date": target.isoformat(),
            "used_md": "",
            "day_offset": None,
            "candidate_count": 0,
            "threshold": threshold,
            "fallback_global": False,
        }
    exclude = set(exclude_ids or ())
    by_md: dict[str, list[dict]] = {}
    for item in items:
        by_md.setdefault(item["md"], []).append(item)
    for arr in by_md.values():
        arr.sort(key=lambda x: (x.get("memory", -1.0), x.get("id", 0)), reverse=True)

    target_md = f"{target.month:02d}-{target.day:02d}"
    target_doy = _md_to_day_of_year(target_md)
    if target_doy is None:
        raise FrameError(f"无法解析目标日期：{target_md}")
    for offset in range(365):
        doy = target_doy - offset
        if doy <= 0:
            doy += 365
        md = _day_of_year_to_md(doy)
        arr = by_md.get(md) or []
        if not arr:
            continue
        usable = [p for p in arr if p["id"] not in exclude]
        candidates = [p for p in usable if p["memory"] > threshold]
        if not candidates:
            continue
        if len(candidates) >= count:
            chosen = random.sample(candidates, count)
        else:
            chosen = list(candidates)
            for extra in usable:
                if extra["id"] in {p["id"] for p in chosen}:
                    continue
                chosen.append(extra)
                if len(chosen) >= count:
                    break
        info = {
            "target_date": target.isoformat(),
            "used_md": md,
            "day_offset": -offset,
            "candidate_count": len(candidates),
            "threshold": threshold,
            "fallback_global": False,
            "primary_ids": [p["id"] for p in chosen],
        }
        return chosen, info

    # No month-day in the last year has a > threshold photo.  This matches
    # InkTime's global fallback: the highest-memory photos of the whole library.
    global_items = [p for p in items if p["id"] not in exclude]
    global_items.sort(key=lambda x: (x.get("memory", -1.0), x.get("id", 0)), reverse=True)
    chosen = global_items[:count]
    info = {
        "target_date": target.isoformat(),
        "used_md": str(chosen[0].get("md") or "") if chosen else "",
        "day_offset": None,
        "candidate_count": len(chosen),
        "threshold": threshold,
        "fallback_global": True,
        "primary_ids": [p["id"] for p in chosen],
    }
    return chosen, info


def _dedupe(items: list[dict], seen: set[int]) -> list[dict]:
    out = []
    for item in items:
        if item["id"] in seen:
            continue
        seen.add(item["id"])
        out.append(item)
    return out


def build_candidate_list(
    target: date,
    items: list[dict],
    threshold: float,
    count: int = 5,
    exclude_ids: Optional[set[int]] = None,
) -> tuple[list[dict], dict]:
    """Return an attempt order.  The first item is the random pick of the 5 primary
    candidates; remaining primary candidates and fallback photos follow."""
    primary, info = _select_primary(items, target, float(threshold), max(1, int(count)), exclude_ids)
    if not primary and exclude_ids:
        # A reselect with only one usable photo should still be able to fall back
        # to the old photo rather than failing permanently.
        primary, info = _select_primary(items, target, float(threshold), max(1, int(count)), set())
        info["exclude_ignored"] = True
    if not primary:
        return [], info
    primary_ids = {p["id"] for p in primary}
    shuffled = list(primary)
    random.shuffle(shuffled)
    attempts = list(shuffled)
    seen = set(primary_ids) | set(exclude_ids or ())
    used_md = info.get("used_md") or ""

    # Remaining same month-day qualified photos first, then other dates.
    same_md = [p for p in items if p.get("md") == used_md and p["memory"] > float(threshold)]
    same_md.sort(key=lambda x: (x.get("memory", -1.0), x.get("id", 0)), reverse=True)
    attempts.extend(_dedupe(same_md, seen))

    global_ok = [p for p in items if p["memory"] > float(threshold)]
    global_ok.sort(key=lambda x: (x.get("memory", -1.0), x.get("id", 0)), reverse=True)
    attempts.extend(_dedupe(global_ok, seen))

    global_all = sorted(items, key=lambda x: (x.get("memory", -1.0), x.get("id", 0)), reverse=True)
    attempts.extend(_dedupe(global_all, seen))
    info["attempt_ids"] = [p["id"] for p in attempts[:MAX_ATTEMPTS]]
    return attempts[:MAX_ATTEMPTS], info


# ---------------------------------------------------------------------------
# AI crop check / recrop
# ---------------------------------------------------------------------------


def _font_path(settings: dict) -> str:
    raw = str(settings.get("font_path") or "").strip()
    if raw:
        p = Path(raw)
        if not p.is_absolute():
            p = config.BASE_DIR / p
        if p.exists():
            return str(p)
    for candidate in FONT_CANDIDATES:
        if Path(candidate).exists():
            return candidate
    return ""


def _load_font(settings: dict, size: int, *, bold: bool = False):
    path = _font_path(settings)
    if path:
        for index in (2, 0):
            try:
                return ImageFont.truetype(path, size=size, index=index)
            except Exception:
                continue
    logger.warning("未找到可用的中文字体，电子相框文案将使用 Pillow 默认字体")
    return ImageFont.load_default()


def _open_photo(path: Path) -> Image.Image:
    with Image.open(path) as src:
        img = ImageOps.exif_transpose(src)
        return img.convert("RGB")


def _center_crop_box(im: Image.Image) -> tuple[float, float, float, float]:
    """Fixed Spectra-v2 cover crop: 1x zoom, center (0.49, 0.52)."""
    w, h = im.size
    if w <= 0 or h <= 0:
        raise FrameError("原图尺寸非法")
    target_ratio = CANVAS_WIDTH / PHOTO_HEIGHT
    cw = min(float(w), float(h) * target_ratio)
    ch = cw / target_ratio
    x = (float(w) - cw) * 0.49
    y = (float(h) - ch) * 0.52
    x = max(0.0, min(float(w) - cw, x))
    y = max(0.0, min(float(h) - ch, y))
    return (x / w, y / h, cw / w, ch / h)


def _fit_box_to_ratio(box: tuple[float, float, float, float], target_ratio: float) -> tuple[float, float, float, float]:
    x, y, w, h = [float(v) for v in box]
    x = max(0.0, min(1.0, x))
    y = max(0.0, min(1.0, y))
    w = max(0.0001, min(1.0, w))
    h = max(0.0001, min(1.0, h))
    cx, cy = x + w / 2.0, y + h / 2.0
    if w / h > target_ratio:
        h = w / target_ratio
    else:
        w = h * target_ratio
    if w > 1.0:
        w = 1.0
        h = w / target_ratio
    if h > 1.0:
        h = 1.0
        w = h * target_ratio
    x = max(0.0, min(1.0 - w, cx - w / 2.0))
    y = max(0.0, min(1.0 - h, cy - h / 2.0))
    return (x, y, w, h)


def _parse_crop_box(raw: Any, size: tuple[int, int]) -> Optional[tuple[float, float, float, float]]:
    if raw is None:
        return None
    vals = None
    if isinstance(raw, (list, tuple)) and len(raw) == 4:
        try:
            vals = [float(v) for v in raw]
        except Exception:
            return None
    elif isinstance(raw, dict):
        try:
            if all(k in raw for k in ("x", "y", "w", "h")):
                vals = [float(raw[k]) for k in ("x", "y", "w", "h")]
            elif all(k in raw for k in ("x", "y", "width", "height")):
                vals = [float(raw[k]) for k in ("x", "y", "width", "height")]
        except Exception:
            return None
    if vals is None or not all(math.isfinite(v) for v in vals):
        return None
    x, y, w, h = vals
    w_img, h_img = size
    if w_img <= 0 or h_img <= 0:
        return None
    # Models sometimes return pixels even when asked for normalized coords.
    if x > 1.001 or y > 1.001 or w > 1.001 or h > 1.001:
        x, w = x / w_img, w / w_img
        y, h = y / h_img, h / h_img
    if w <= 0.001 or h <= 0.001 or x < -0.05 or y < -0.05 or x > 1.05 or y > 1.05:
        return None
    if x + w > 1.05 or y + h > 1.05:
        return None
    return _fit_box_to_ratio((x, y, w, h), CANVAS_WIDTH / PHOTO_HEIGHT)


def _box_to_pixels(box: tuple[float, float, float, float], size: tuple[int, int]) -> tuple[int, int, int, int]:
    x, y, w, h = box
    w_img, h_img = size
    left = max(0, min(w_img - 1, int(round(x * w_img))))
    top = max(0, min(h_img - 1, int(round(y * h_img))))
    right = max(left + 1, min(w_img, int(round((x + w) * w_img))))
    bottom = max(top + 1, min(h_img, int(round((y + h) * h_img))))
    return left, top, right, bottom


def _crop_photo(im: Image.Image, box: tuple[float, float, float, float]) -> Image.Image:
    box = _fit_box_to_ratio(box, CANVAS_WIDTH / PHOTO_HEIGHT)
    l, t, r, b = _box_to_pixels(box, im.size)
    return im.crop((l, t, r, b)).resize((CANVAS_WIDTH, PHOTO_HEIGHT), Image.LANCZOS)


def _review_composite(original: Image.Image, crop: Image.Image) -> Image.Image:
    max_side = 700
    thumb = original.copy()
    thumb.thumbnail((max_side, max_side), Image.LANCZOS)
    label_h = 28
    canvas = Image.new("RGB", (thumb.width + 20 + CANVAS_WIDTH, max(thumb.height, PHOTO_HEIGHT) + label_h), (255, 255, 255))
    canvas.paste(thumb, (0, label_h + max(0, (PHOTO_HEIGHT - thumb.height) // 2)))
    canvas.paste(crop, (thumb.width + 20, label_h))
    draw = ImageDraw.Draw(canvas)
    try:
        font = ImageFont.truetype(FONT_CANDIDATES[0], 18)
    except Exception:
        font = ImageFont.load_default()
    draw.text((4, 6), "ORIGINAL (left)  /  CROP 480x700 (right)", fill=(0, 0, 0), font=font)
    return canvas


def _image_b64(im: Image.Image, quality: int = 88) -> str:
    buf = io.BytesIO()
    im.convert("RGB").save(buf, format="JPEG", quality=int(quality), optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _coerce_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value or "").strip().lower() in ("1", "true", "yes", "y", "ok", "通过")


def _enabled_channels() -> list[dict]:
    return [
        ch for ch in db.list_channels(only_enabled=True)
        if ch.get("base_url") and ch.get("model_name")
    ]


def _ai_crop_check(original: Image.Image, crop: Image.Image, settings: dict,
                   allow_outside_window: bool = False) -> dict:
    channels = _enabled_channels()
    if not channels:
        raise FrameError("没有启用的视觉模型渠道，无法进行裁剪 AI 校验")
    channels = analyzer.available_channels(channels, allow_outside_window=allow_outside_window)
    if not channels:
        raise FrameError("当前时间段没有处于可用时段的视觉模型渠道，无法进行裁剪 AI 校验")
    analysis = settings.get("analysis") or {}
    review = _review_composite(original, crop)
    b64 = _image_b64(review, 88)

    def parse(data: dict) -> dict:
        raw = analyzer.parse_json_object(analyzer.extract_content(data))
        ok = _coerce_bool(raw.get("ok"))
        reason = str(raw.get("reason") or "").strip()[:800]
        crop_box = None if ok else _parse_crop_box(raw.get("crop"), original.size)
        return {"ok": ok, "reason": reason, "crop": crop_box, "raw_crop": raw.get("crop")}

    try:
        parsed, channel = analyzer.call_with_fallback(
            channels,
            CROP_SYSTEM_PROMPT,
            CROP_USER_PROMPT,
            b64,
            temperature=0.1,
            max_tokens=512,
            timeout=min(float(analysis.get("timeout_sec") or 600), 300.0),
            cooldown_sec=float(analysis.get("failover_cooldown_sec") or 0),
            parser=parse,
            log=lambda msg: logger.info("电子相框 AI 裁剪校验：%s", msg),
            allow_outside_window=allow_outside_window,
        )
    except Exception as exc:
        raise FrameError(f"AI 裁剪校验请求失败：{exc}") from exc
    parsed["model"] = channel.get("name") or channel.get("model_name") or ""
    return parsed


# ---------------------------------------------------------------------------
# E6 palette, dithering, bin encoding
# ---------------------------------------------------------------------------


def _palette():
    if not PALETTE_PATH.exists():
        raise FrameError(f"6 色墨水屏调色板不存在：{PALETTE_PATH}")
    try:
        from epaper_dithering import Palette
    except Exception as exc:
        raise FrameError("缺少 epaper-dithering 依赖，无法生成 6 色抖动图") from exc
    return Palette.load(str(PALETTE_PATH))


def _dither_photo(photo: Image.Image, settings: dict) -> Image.Image:
    """Conservative Spectra 6 v2 pipeline: Sierra + light DBS.

    The fixed parameters mirror the reference implementation supplied for
    Waveshare 7.3" panels; AI crop checks are controlled separately by the
    caller and must not mutate these tone/dither settings.
    """
    try:
        from epaper_dithering import DitherOptions, DbsParams, dither_image
    except Exception as exc:
        raise FrameError("缺少 epaper-dithering 依赖，无法生成 6 色抖动图") from exc
    palette = _palette()
    opts = DitherOptions(
        mode="sierra",
        serpentine=True,
        exposure=1.0353,
        saturation=0.96,
        shadows=0.16,
        highlights=0.14,
        tone=0.08,
        gamut=0.45,
        dbs=DbsParams(viewing_distance_cm=50.0, ppi=127.0, max_passes=4),
        anchor=True,
        snap=True,
    )
    try:
        return dither_image(photo, palette, opts)
    except Exception as exc:
        raise FrameError(f"6 色抖动失败：{exc}") from exc


def _format_date_display(date_str: str) -> str:
    if not date_str:
        return ""
    parts = str(date_str).split("-")
    if len(parts) < 3:
        return str(date_str)
    try:
        return f"{parts[0]}.{int(parts[1])}.{int(parts[2])}"
    except Exception:
        return str(date_str)


def _format_location(item: dict) -> str:
    city = str(item.get("exif_city") or "").strip()
    if city:
        return city
    lat, lon = item.get("exif_gps_lat"), item.get("exif_gps_lon")
    if lat is None or lon is None:
        return ""
    try:
        return f"{float(lat):.5f}, {float(lon):.5f}"
    except Exception:
        return ""


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font, max_width: int, max_lines: int) -> list[str]:
    if not text:
        return []
    lines: list[str] = []
    line = ""
    closing = "，。！？；：、）》】』”’…"
    for ch in str(text):
        test = line + ch
        if draw.textlength(test, font=font) <= max_width or (line and ch in closing):
            line = test
        else:
            if line:
                lines.append(line.rstrip())
            line = ch.lstrip()
            if len(lines) >= max_lines:
                break
    if line and len(lines) < max_lines:
        lines.append(line.rstrip())
    return lines


def _footer_image(item: dict, settings: dict) -> Image.Image:
    footer = Image.new("RGB", (CANVAS_WIDTH, TEXT_HEIGHT), (255, 255, 255))
    draw = ImageDraw.Draw(footer)
    font_big = _load_font(settings, 22)
    font_small = _load_font(settings, 20)
    padding_x = 24
    text_top = 10
    text_width = CANVAS_WIDTH - 2 * padding_x
    side = item.get("side_caption") or ""
    y = text_top
    for line in _wrap_text(draw, side, font_big, text_width, 2):
        draw.text((padding_x, y), line, font=font_big, fill=(0, 0, 0))
        y += 24
    date_display = _format_date_display(str(item.get("exif_date") or ""))
    loc = _format_location(item)
    second_y = text_top + 54
    draw.text((padding_x, second_y), date_display, font=font_small, fill=(0, 0, 0))
    loc_w = draw.textlength(loc, font=font_small)
    loc_x = max(padding_x, padding_x + text_width - loc_w)
    draw.text((loc_x, second_y), loc, font=font_small, fill=(0, 0, 0))
    # Keep lettering as solid panel ink; do not pass text through DBS.
    return footer.convert("L").point(lambda p: 0 if p < 160 else 255).convert("RGB")


def _pack_e6(indices: list[int]) -> bytes:
    if len(indices) != CANVAS_WIDTH * CANVAS_HEIGHT:
        raise FrameError(f"最终图像像素数错误：{len(indices)}")
    data = bytearray(BIN_BYTES)
    pos = 0
    for i in range(0, len(indices), 2):
        a = E6_NIBBLES[int(indices[i])]
        b = E6_NIBBLES[int(indices[i + 1])]
        data[pos] = ((a & 0x0F) << 4) | (b & 0x0F)
        pos += 1
    return bytes(data)


def _render_final(item: dict, cropped: Image.Image, settings: dict) -> tuple[bytes, bytes, Image.Image]:
    photo = _dither_photo(cropped, settings)
    if photo.size != (CANVAS_WIDTH, PHOTO_HEIGHT):
        raise FrameError(f"抖动图像尺寸错误：{photo.size}")
    footer = _footer_image(item, settings)
    footer_l = footer.convert("L")
    footer_indices = [0 if px < 160 else 1 for px in footer_l.getdata()]
    photo_indices = list(photo.getdata())
    indices = photo_indices + footer_indices
    bin_data = _pack_e6(indices)
    palette_rgb = _palette().preview_rgb()
    black = tuple(int(c) for c in palette_rgb[0])
    white = tuple(int(c) for c in palette_rgb[1])
    footer_preview = Image.new("RGB", (CANVAS_WIDTH, TEXT_HEIGHT), white)
    fp = footer_preview.load()
    for pos, idx in enumerate(footer_indices):
        if idx == 0:
            y, x = divmod(pos, CANVAS_WIDTH)
            fp[x, y] = black
    preview = Image.new("RGB", (CANVAS_WIDTH, CANVAS_HEIGHT), white)
    preview.paste(photo.convert("RGB"), (0, 0))
    preview.paste(footer_preview, (0, PHOTO_HEIGHT))
    buf = io.BytesIO()
    preview.save(buf, format="PNG", optimize=True)
    return bin_data, buf.getvalue(), preview


def decode_e6_bin(data: bytes) -> Image.Image:
    if len(data) != BIN_BYTES:
        raise FrameError(f"BIN 文件大小错误：{len(data)} 字节，期望 {BIN_BYTES}")
    palette = _palette()
    rgb = palette.preview_rgb()
    nibble_to_rgb = {}
    for idx, nibble in enumerate(E6_NIBBLES):
        color = rgb[idx]
        nibble_to_rgb[nibble] = (int(color[0]), int(color[1]), int(color[2]))
    img = Image.new("RGB", (CANVAS_WIDTH, CANVAS_HEIGHT), (255, 255, 255))
    pixels = img.load()
    pos = 0
    for byte in data:
        hi = nibble_to_rgb.get((byte >> 4) & 0x0F, (255, 255, 255))
        lo = nibble_to_rgb.get(byte & 0x0F, (255, 255, 255))
        y, x = divmod(pos, CANVAS_WIDTH)
        pixels[x, y] = hi
        pos += 1
        y, x = divmod(pos, CANVAS_WIDTH)
        pixels[x, y] = lo
        pos += 1
    return img


# ---------------------------------------------------------------------------
# Generation
# ---------------------------------------------------------------------------


def _candidate_brief(item: dict) -> dict:
    return {
        "id": item.get("id"),
        "filename": item.get("filename"),
        "path": item.get("path"),
        "memory_score": item.get("memory"),
        "exif_date": item.get("date"),
        "side_caption": item.get("side_caption"),
        "exif_city": item.get("exif_city"),
    }


def generate_for_date(target: date, settings: dict, *, exclude_ids: Optional[set[int]] = None,
                      allow_outside_window: bool = False) -> dict:
    """Select, AI-validate/crop, dither and render one date.  Nothing is uploaded."""
    frame_settings = settings.get("photo_frame") or {}
    all_items = _photo_items()
    reps = _burst_representatives(all_items)
    items = [p for p in all_items if int(p["id"]) in reps]
    if not items:
        raise FrameError("没有可用的已分析照片（需要分析完成且带拍摄日期）")
    count = max(1, int(frame_settings.get("candidate_count") or 5))
    threshold = float(frame_settings.get("memory_threshold") or 70.0)
    unused = [p for p in items if not p.get("displayed")]
    displayed = [p for p in items if p.get("displayed")]
    attempts, selection = build_candidate_list(target, unused, threshold, count, exclude_ids)
    if not attempts and unused:
        # The un-displayed pool had no date-compatible selection; let the all-photo
        # path below run as the final fallback.
        attempts, selection = build_candidate_list(target, displayed, threshold, count, exclude_ids)
        selection["displayed_fallback"] = True
    if not attempts:
        attempts, selection = build_candidate_list(target, items, threshold, count, exclude_ids)
        selection["displayed_fallback"] = True
    else:
        # Only reach already-displayed photos after the un-displayed attempts fail.
        if unused:
            extra, _ = build_candidate_list(target, displayed, threshold, count, exclude_ids)
            if extra:
                seen = {p.get("id") for p in attempts}
                attempts.extend([p for p in extra if p.get("id") not in seen])
                seen |= {p.get("id") for p in attempts}
        selection.setdefault("displayed_fallback", False)
    if not attempts:
        raise FrameError("没有符合条件的照片可供选片")
    rejected = []
    for idx, item in enumerate(attempts):
        path = Path(str(item.get("path") or ""))
        if not path.exists():
            rejected.append({"photo_id": item.get("id"), "reason": "源文件不存在"})
            continue
        try:
            original = _open_photo(path)
        except Exception as exc:
            rejected.append({"photo_id": item.get("id"), "reason": f"读取失败：{exc}"})
            continue
        try:
            box = _center_crop_box(original)
            cropped = _crop_photo(original, box)
            checks = []
            method = "center"
            # The Spectra-v2 reference algorithm fixes the crop.  AI recrop is
            # opt-in only so the deterministic crop/centre can be reproduced.
            if bool(frame_settings.get("ai_crop_check", False)):
                check1 = _ai_crop_check(original, cropped, settings, allow_outside_window)
                checks.append(check1)
                if not check1.get("ok"):
                    ai_crop = check1.get("crop")
                    if not ai_crop:
                        rejected.append({"photo_id": item.get("id"), "reason": f"AI 要求重裁但未给出裁剪框：{check1.get('reason', '')}"})
                        continue
                    box = _fit_box_to_ratio(ai_crop, CANVAS_WIDTH / PHOTO_HEIGHT)
                    cropped = _crop_photo(original, box)
                    check2 = _ai_crop_check(original, cropped, settings, allow_outside_window)
                    checks.append(check2)
                    method = "ai"
                    if not check2.get("ok"):
                        rejected.append({"photo_id": item.get("id"), "reason": f"二次 AI 校验仍不通过：{check2.get('reason', '')}"})
                        continue
            bin_data, preview_data, preview = _render_final(item, cropped, settings)
            checks_j = [dict(c) for c in checks]
            return {
                "item": item,
                "bin_data": bin_data,
                "preview_data": preview_data,
                "preview": preview,
                "selection_json": {
                    **selection,
                    "chosen_id": item.get("id"),
                    "chosen_filename": item.get("filename"),
                    "chosen_memory_score": item.get("memory"),
                    "chosen_displayed_before": bool(item.get("displayed")),
                    "chosen_burst_group": item.get("burst_group"),
                    "attempted_count": idx + 1,
                    "rejected": rejected,
                },
                "crop_json": {
                    "box": list(box),
                    "method": method,
                    "source_size": list(original.size),
                    "canvas": [CANVAS_WIDTH, PHOTO_HEIGHT],
                },
                "ai_json": checks_j,
            }
        except FrameError:
            # AI/channel outage should not cause us to burn through every photo.
            raise
        except Exception as exc:
            rejected.append({"photo_id": item.get("id"), "reason": f"渲染失败：{exc}"})
            logger.warning("电子相框：照片 %s 处理失败：%s", item.get("id"), exc)
    raise FrameError(f"候选照片都未通过裁剪校验：{rejected[-1]['reason'] if rejected else '未知原因'}")


# ---------------------------------------------------------------------------
# WebDAV helpers
# ---------------------------------------------------------------------------


def _webdav_configured(settings: dict) -> bool:
    return bool(
        str(settings.get("webdav_url") or "").strip()
        and str(settings.get("webdav_username") or "").strip()
        and str(settings.get("webdav_password") or "")
    )


def _webdav_client(settings: dict) -> WebDAVClient:
    if not _webdav_configured(settings):
        raise FrameError("电子相框未配置坚果云 WebDAV（账号、应用密码和地址）")
    return WebDAVClient(
        settings.get("webdav_url") or "",
        settings.get("webdav_username") or "",
        settings.get("webdav_password") or "",
        settings.get("webdav_directory") or "",
    )


def _normalize_directory(value: str) -> str:
    return WebDAVClient._normalize_directory(value)


def _is_expected_date_bin(name: str) -> Optional[date]:
    match = BIN_NAME_RE.match(str(name or ""))
    if not match:
        return None
    try:
        return date.fromisoformat(match.group(1))
    except Exception:
        return None


def _window_dates(days: int, today: Optional[date] = None) -> list[date]:
    start = today or date.today()
    return [start + timedelta(days=i) for i in range(max(1, int(days)))]


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except Exception:
            pass
        raise


def _uploaded_at():
    return datetime.now()


# ---------------------------------------------------------------------------
# Background manager / daily scheduler
# ---------------------------------------------------------------------------


class FrameManager:
    def __init__(self) -> None:
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._lock = threading.RLock()
        self._queue: "queue.Queue[dict]" = queue.Queue()
        self._pending: set[str] = set()
        self._state: dict = {
            "running": False,
            "action": None,
            "date": None,
            "message": "",
            "error": None,
            "started_at": None,
            "finished_at": None,
            "last_summary": None,
            "total": 0,
            "completed": 0,
            "failed": 0,
            "percent": 0.0,
        }
        self._remote_cache: Optional[dict[str, dict]] = None
        self._remote_error: Optional[str] = None
        self._remote_at = 0.0
        self._remote_lock = threading.RLock()

    def start(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="inkpick-frame", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def enqueue_daily(self, manual: bool = True, allow_outside_window: bool = False) -> bool:
        return self._submit("daily", {
            "action": "daily", "manual": manual, "allow_outside_window": allow_outside_window,
        })

    def enqueue_reselect(self, day: str, manual: bool = True,
                          allow_outside_window: bool = False) -> bool:
        d = _parse_date(day)
        if not d:
            raise ValueError("日期格式应为 YYYY-MM-DD")
        return self._submit(f"reselect:{d.isoformat()}", {
            "action": "reselect", "date": d.isoformat(), "manual": manual,
            "allow_outside_window": allow_outside_window,
        })

    def _submit(self, key: str, item: dict) -> bool:
        with self._lock:
            if key in self._pending:
                return False
            self._pending.add(key)
            self._queue.put(item)
        return True

    def _finish(self, key: str) -> None:
        with self._lock:
            self._pending.discard(key)
            self._queue.task_done()

    def _set_state(self, **patch) -> None:
        with self._lock:
            self._state.update(patch)

    def _maybe_daily(self) -> None:
        settings = db.get_settings().get("photo_frame") or {}
        if not bool(settings.get("enabled")):
            return
        today = date.today().isoformat()
        last_success = db.get_frame_state("last_success_date")
        if str(last_success or "") == today:
            return
        last_attempt_raw = str(db.get_frame_state("last_attempt_at") or "")
        if last_attempt_raw:
            try:
                last_attempt = datetime.fromisoformat(last_attempt_raw)
                if last_attempt.date() == date.today() and (datetime.now() - last_attempt).total_seconds() < 1800:
                    return
            except Exception:
                pass
        self.enqueue_daily(manual=False)

    def _loop(self) -> None:
        while not self._stop.is_set():
            item = None
            try:
                item = self._queue.get(timeout=5.0)
            except queue.Empty:
                item = None
            if item is None:
                try:
                    self._maybe_daily()
                except Exception:
                    logger.exception("电子相框调度检查失败")
                continue
            try:
                allow_outside = bool(item.get("allow_outside_window"))
                if item.get("action") == "daily":
                    self._run_daily(bool(item.get("manual")), allow_outside)
                elif item.get("action") == "reselect":
                    self._run_reselect(str(item.get("date") or ""), allow_outside)
            except Exception:
                logger.exception("电子相框后台任务失败")
            finally:
                if item.get("action") == "daily":
                    self._finish("daily")
                elif item.get("action") == "reselect":
                    self._finish(f"reselect:{item.get('date')}")

    def _run_daily(self, manual: bool, allow_outside_window: bool = False) -> None:
        settings = db.get_settings()
        frame_settings = settings.get("photo_frame") or {}
        now = datetime.now()
        today = date.today()
        today_s = today.isoformat()
        days = max(1, int(frame_settings.get("days_ahead") or 30))
        db.set_frame_state("last_attempt_at", now.isoformat())
        self._set_state(
            running=True, action="daily", date=None, message="正在清理过期文件并检查未来 30 天…",
            error=None, started_at=now.isoformat(), finished_at=None,
            total=days, completed=0, failed=0, percent=0.0,
        )
        try:
            try:
                db.reconcile_frame_displayed()
            except Exception as exc:
                logger.warning("电子相框：预同步已展示状态失败：%s", exc)
            client = _webdav_client(frame_settings)
            client.ensure_directory()
            files = client.list_files()
            removed = []
            for name in list(files.keys()):
                d = _is_expected_date_bin(name)
                if d and d < today:
                    client.delete_file(name)
                    removed.append(name)
            files = client.list_files()
            remote_dates = {}
            for name, meta in files.items():
                d = _is_expected_date_bin(name)
                if d:
                    remote_dates[d] = meta
            expected = _window_dates(days, today)
            missing = [d for d in expected if d not in remote_dates or int(remote_dates[d].get("size") or 0) != BIN_BYTES]
            completed_days = max(0, days - len(missing))
            summary = {
                "date": today_s,
                "removed": removed,
                "missing_before": [d.isoformat() for d in missing],
                "generated": [],
                "total_days": days,
                "completed_days": completed_days,
            }
            self._set_state(
                total=days, completed=completed_days, failed=0,
                percent=round((completed_days / days) * 100, 1) if days else 0.0,
            )
            for prompt_date in missing:
                self._set_state(
                    date=prompt_date.isoformat(),
                    message=f"正在选片 {prompt_date.isoformat()}…",
                    progress_note=f"{completed_days}/{days}",
                )
                rec = self._generate_and_upload(
                    prompt_date, settings, client,
                    allow_outside_window=allow_outside_window,
                )
                summary["generated"].append(prompt_date.isoformat())
                completed_days += 1
                summary["completed_days"] = completed_days
                self._set_state(
                    completed=completed_days,
                    percent=round((completed_days / days) * 100, 1) if days else 0.0,
                    progress_note=f"{completed_days}/{days}",
                )
                logger.info("电子相框：已生成并上传 %s（%s）", prompt_date.isoformat(), rec.get("photo_filename") or "?")
            db.set_frame_state("last_success_date", today_s)
            db.set_frame_state("last_attempt_at", datetime.now().isoformat())
            db.set_frame_state("last_error", None)
            db.set_frame_state("last_summary", summary)
            self._set_state(
                running=False, action=None, date=None, message=f"未来 {days} 天已检查完成",
                error=None, finished_at=datetime.now().isoformat(), last_summary=summary,
                completed_days=completed_days,
                percent=round((completed_days / days) * 100, 1) if days else 0.0,
            )
            self._invalidate_remote()
            logger.info(
                "电子相框：每日检查完成，清理 %s 个过期文件，补齐 %s 个日期",
                len(removed), len(summary["generated"]),
            )
        except Exception as exc:
            db.set_frame_state("last_attempt_at", datetime.now().isoformat())
            db.set_frame_state("last_error", str(exc))
            self._set_state(
                running=False, action=None, date=None, message="每日检查失败",
                error=str(exc), finished_at=datetime.now().isoformat(),
                failed=1,
            )
            logger.error("电子相框：每日检查失败：%s", exc)
            raise

    def _run_reselect(self, day: str, allow_outside_window: bool = False) -> None:
        target = _parse_date(day)
        if not target:
            raise FrameError("日期格式应为 YYYY-MM-DD")
        settings = db.get_settings()
        frame_settings = settings.get("photo_frame") or {}
        now = datetime.now()
        self._set_state(
            running=True, action="reselect", date=target.isoformat(),
            message=f"正在重新选片 {target.isoformat()}…", error=None,
            started_at=now.isoformat(), finished_at=None,
            total=1, completed=0, failed=0, percent=0.0,
        )
        try:
            client = _webdav_client(frame_settings)
            existing = db.get_frame_output(target)
            exclude = set()
            if existing and existing.get("photo_id"):
                exclude.add(int(existing["photo_id"]))
            rec = self._generate_and_upload(
                target, settings, client, exclude_ids=exclude,
                allow_outside_window=allow_outside_window,
            )
            self._invalidate_remote()
            self._set_state(
                running=False, action=None, date=None,
                message=f"{target.isoformat()} 已重新选片并替换坚果云文件",
                error=None, finished_at=datetime.now().isoformat(), last_summary=None,
                total=1, completed=1, failed=0, percent=100.0,
            )
            logger.info("电子相框：%s 重新选片完成（%s）", target.isoformat(), rec.get("photo_filename") or "?")
        except Exception as exc:
            self._set_state(
                running=False, action=None, date=None, message="重新选片失败",
                error=str(exc), finished_at=datetime.now().isoformat(),
                total=1, completed=0, failed=1, percent=0.0,
            )
            logger.error("电子相框：%s 重新选片失败：%s", day, exc)
            raise

    def _generate_and_upload(
        self,
        target: date,
        settings: dict,
        client: WebDAVClient,
        *,
        exclude_ids: Optional[set[int]] = None,
        allow_outside_window: bool = False,
    ) -> dict:
        result = generate_for_date(
            target, settings, exclude_ids=exclude_ids, allow_outside_window=allow_outside_window
        )
        filename = f"{target.isoformat()}.bin"
        client.put_file(filename, result["bin_data"])
        bin_path = FRAME_BIN_DIR / filename
        preview_path = FRAME_PREVIEW_DIR / f"{target.isoformat()}.png"
        _atomic_write(bin_path, result["bin_data"])
        _atomic_write(preview_path, result["preview_data"])
        item = result["item"]
        result["selection_json"]["mark_displayed"] = True
        rec = {
            "photo_id": item.get("id"),
            "photo_path": item.get("path") or "",
            "selection_json": result["selection_json"],
            "crop_json": result["crop_json"],
            "ai_json": result["ai_json"],
            "bin_path": str(bin_path),
            "preview_path": str(preview_path),
            "bin_size": len(result["bin_data"]),
            "webdav_path": filename,
            "status": "done",
            "error": None,
            "uploaded_at": _uploaded_at(),
        }
        db.upsert_frame_output(target, rec)
        # Every booked date (auto or manual) reserves its photo immediately.
        # Rebuilding from frame_outputs also releases a replaced photo when no
        # other date still uses it.
        try:
            db.reconcile_frame_displayed()
        except Exception as exc:
            logger.warning("电子相框：同步已展示状态失败：%s", exc)
        return {"filename": filename, "photo_filename": item.get("filename"), "bin_size": len(result["bin_data"])}

    def _invalidate_remote(self) -> None:
        self._remote_at = 0.0

    def remote_files(self, force: bool = False) -> tuple[Optional[dict[str, dict]], Optional[str]]:
        settings = db.get_settings().get("photo_frame") or {}
        if not _webdav_configured(settings):
            return None, "未配置坚果云 WebDAV"
        with self._remote_lock:
            if not force and self._remote_cache is not None and time.monotonic() - self._remote_at < 5.0:
                return self._remote_cache, self._remote_error
            try:
                client = _webdav_client(settings)
                files = client.list_files()
                self._remote_cache = files
                self._remote_error = None
                self._remote_at = time.monotonic()
                return files, None
            except Exception as exc:
                self._remote_error = str(exc)
                self._remote_at = time.monotonic()
                return None, self._remote_error

    def status(self) -> dict:
        with self._lock:
            state = dict(self._state)
            state["queued"] = list(self._pending)
        state["last_success_date"] = db.get_frame_state("last_success_date")
        state["last_attempt_at"] = db.get_frame_state("last_attempt_at")
        state["last_error"] = db.get_frame_state("last_error")
        state["last_summary"] = db.get_frame_state("last_summary")
        return state


manager = FrameManager()
