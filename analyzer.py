from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import math
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

import requests
from PIL import ExifTags, Image, ImageFilter, ImageOps, ImageStat
import pillow_heif

import config
import db
import defaults
import faces

pillow_heif.register_heif_opener()

Image.MAX_IMAGE_PIXELS = None  # 允许超大照片，避免 DecompressionBomb 警告中断
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 模型渠道调度（带冷却与图片级 failover）
# ---------------------------------------------------------------------------

_channel_lock = threading.Lock()
_channel_last_ok_id: Optional[int] = None
_channel_cooldown: dict[int, float] = {}
_channel_inflight: dict[int, int] = {}


# ---------------------------------------------------------------------------
# Model channel time windows
# ---------------------------------------------------------------------------


def _availability_minutes(raw: str, *, allow_24: bool = False) -> int:
    value = str(raw or "").strip()
    match = re.match(r"^(\d{1,2}):(\d{2})$", value)
    if not match:
        raise ValueError("时段格式应为 HH:MM，例如 18:00-09:00")
    hour, minute = int(match.group(1)), int(match.group(2))
    if minute > 59 or hour > 24 or (hour == 24 and (minute != 0 or not allow_24)):
        raise ValueError("时间超出范围（结束时间可使用 24:00）")
    return hour * 60 + minute


def _availability_days(raw) -> list[int]:
    if isinstance(raw, str):
        parts = [p for p in re.split(r"[,\s]+", raw.strip()) if p]
    elif isinstance(raw, (list, tuple)):
        parts = [str(p) for p in raw]
    else:
        raise ValueError("可用时段的星期必须是 1~7（1=周一，7=周日）")
    days: set[int] = set()
    for part in parts:
        if "-" in part:
            bits = part.split("-", 1)
            if len(bits) != 2 or not bits[0].isdigit() or not bits[1].isdigit():
                raise ValueError("可用时段的星期格式无效（例：1-5 或 6,7）")
            start, end = int(bits[0]), int(bits[1])
            if start > end or start < 1 or end > 7:
                raise ValueError("可用时段的星期必须在 1~7 之间")
            days.update(range(start, end + 1))
        else:
            if not part.isdigit() or not (1 <= int(part) <= 7):
                raise ValueError("可用时段的星期必须在 1~7 之间")
            days.add(int(part))
    if not days:
        raise ValueError("可用时段至少需要选择一天")
    return sorted(days)


def parse_availability_rules(raw: Any) -> list[dict]:
    """Normalize channel time windows.

    Accepts the UI's line format (``1-5 18:00-09:00``) or structured dicts.
    Empty input means "always available".
    """
    if raw is None:
        return []
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        parsed: list[dict] = []
        for line in re.split(r"[\n;]+", text):
            line = line.strip()
            if not line:
                continue
            match = re.match(
                r"^([0-9][0-9,\s-]*?)\s+(\d{1,2}:\d{2})\s*[-–~]\s*(\d{1,2}:\d{2})$",
                line,
            )
            if not match:
                raise ValueError(f"可用时段格式无效：{line}（例：1-5 18:00-09:00）")
            days_raw, start_raw, end_raw = match.groups()
            parsed.append({
                "days": _availability_days(days_raw.strip()),
                "start": start_raw,
                "end": end_raw,
            })
        raw = parsed
    if not isinstance(raw, list):
        raise ValueError("可用时段必须是规则列表或每行一条的文本")
    normalized: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("可用时段规则格式无效")
        days = _availability_days(item.get("days"))
        start = _availability_minutes(item.get("start") or "")
        end = _availability_minutes(item.get("end") or "", allow_24=True)
        if start == end:
            raise ValueError("可用时段的开始和结束不能相同")
        normalized.append({
            "days": days,
            "start": f"{start // 60:02d}:{start % 60:02d}",
            "end": f"{end // 60:02d}:{end % 60:02d}",
        })
    return normalized


def channel_available(ch: dict, now: Optional[datetime] = None) -> bool:
    rules = ch.get("availability") or []
    if not rules:
        return True
    try:
        normalized = parse_availability_rules(rules)
    except Exception:
        logger.warning("channel %s has invalid availability rules; treating as always available", ch.get("id"))
        return True
    if not normalized:
        return True
    current = now or datetime.now()
    day = current.isoweekday()
    previous = 7 if day == 1 else day - 1
    minute = current.hour * 60 + current.minute
    for rule in normalized:
        days = set(rule["days"])
        start = _availability_minutes(rule["start"])
        end = _availability_minutes(rule["end"], allow_24=True)
        if start < end:
            if day in days and start <= minute < end:
                return True
        elif start > end:
            if (day in days and minute >= start) or (previous in days and minute < end):
                return True
    return False


def available_channels(channels: list[dict], allow_outside_window: bool = False,
                       now: Optional[datetime] = None) -> list[dict]:
    if allow_outside_window:
        return list(channels)
    current = now or datetime.now()
    return [ch for ch in channels if channel_available(ch, current)]


def reset_channel_state() -> None:
    global _channel_last_ok_id
    with _channel_lock:
        _channel_last_ok_id = None
        _channel_cooldown.clear()
        _channel_inflight.clear()


def _select_channel(channels: list[dict], tried: set[int]) -> Optional[int]:
    global _channel_last_ok_id
    n = len(channels)
    if n == 0:
        return None
    with _channel_lock:
        order = list(range(n))
        if _channel_last_ok_id is not None:
            ids = [ch.get("id") for ch in channels]
            if _channel_last_ok_id in ids:
                start = ids.index(_channel_last_ok_id)
                order = order[start:] + order[:start]
        now = time.monotonic()
        buckets: list[list[int]] = [[], [], [], []]
        for i in order:
            ch = channels[i]
            cid = ch.get("id")
            if cid in tried or cid is None:
                continue
            cooling = _channel_cooldown.get(cid, 0.0) > now
            busy = _channel_inflight.get(cid, 0) > 0
            if not cooling and not busy:
                buckets[0].append(i)
            elif not cooling:
                buckets[1].append(i)
            elif not busy:
                buckets[2].append(i)
            else:
                buckets[3].append(i)
        for bucket in buckets:
            if bucket:
                i = bucket[0]
                cid = channels[i]["id"]
                _channel_inflight[cid] = _channel_inflight.get(cid, 0) + 1
                return i
        return None


def _release_channel(cid) -> None:
    with _channel_lock:
        cur = _channel_inflight.get(cid, 0)
        if cur > 0:
            _channel_inflight[cid] = cur - 1


def _mark_failure(cid, label: str, reason: str, cooldown_sec: float, log: Optional[Callable[[str], None]]) -> None:
    if cooldown_sec > 0:
        until = time.monotonic() + float(cooldown_sec)
        with _channel_lock:
            _channel_cooldown[cid] = max(_channel_cooldown.get(cid, 0.0), until)
    if log:
        log(f"渠道 {label} 失败（冷却 {cooldown_sec:g}s）：{reason}")


def _mark_success(cid) -> None:
    global _channel_last_ok_id
    with _channel_lock:
        _channel_last_ok_id = cid
        _channel_cooldown[cid] = 0.0


def channel_label(ch: dict) -> str:
    name = ch.get("name") or ch.get("model_name") or "渠道"
    return f"{name}"


def chat_url(base_url: str) -> str:
    u = (base_url or "").strip().rstrip("/")
    if not u:
        raise ValueError("渠道 base_url 为空")
    if u.endswith("/chat/completions"):
        return u
    if u.endswith("/v1") or u.endswith("/v4"):
        return u + "/chat/completions"
    return u + "/v1/chat/completions"


def _headers(ch: dict) -> dict:
    headers = {"Content-Type": "application/json"}
    key = ch.get("api_key") or ""
    if key:
        headers["Authorization"] = f"Bearer {key}"
    extra = ch.get("extra_headers")
    if isinstance(extra, dict):
        for k, v in extra.items():
            headers[str(k)] = str(v)
    return headers


def build_messages(system: str, user_text: str, image_b64: str) -> list:
    return [
        {"role": "system", "content": system},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": user_text},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}},
            ],
        },
    ]


def extract_content(data: dict) -> str:
    choices = data.get("choices") if isinstance(data, dict) else None
    if not choices:
        raise ValueError("模型响应缺少 choices")
    msg = choices[0].get("message") or {}
    content = msg.get("content", "")
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                parts.append(str(item.get("text") or item.get("content") or ""))
            else:
                parts.append(str(item))
        content = "".join(parts)
    if content is None:
        content = ""
    return str(content)


def parse_json_object(text: str) -> dict:
    s = (text or "").strip()
    s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s*```$", "", s)
    try:
        obj = json.loads(s)
    except Exception:
        start = s.find("{")
        end = s.rfind("}")
        if start == -1 or end <= start:
            raise ValueError("模型返回不是有效 JSON")
        obj = json.loads(s[start : end + 1])
    if not isinstance(obj, dict):
        raise ValueError("模型返回不是 JSON 对象")
    return obj


def _post_chat(ch: dict, system: str, user_text: str, image_b64: str, temperature: float,
               max_tokens: Optional[int], timeout: float) -> dict:
    url = chat_url(ch["base_url"])
    body: dict = {
        "model": ch["model_name"],
        "messages": build_messages(system, user_text, image_b64),
        "temperature": float(temperature),
        "stream": False,
    }
    # InkPick 不使用思考模式：按服务商自动附带关闭思考的请求字段。
    body.update(defaults.thinking_off_body(ch.get("provider") or "", ch.get("base_url") or "", ch.get("model_name") or ""))
    # 高级：自定义渠道/模型可通过 extra_body 补充或覆盖请求体字段。
    extra_body = ch.get("extra_body")
    if isinstance(extra_body, dict):
        body.update(extra_body)
    if max_tokens:
        body["max_tokens"] = int(max_tokens)
    resp = requests.post(url, headers=_headers(ch), json=body, timeout=timeout)
    if not resp.ok:
        raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:300]}")
    try:
        return resp.json()
    except Exception as exc:
        raise RuntimeError(f"响应不是 JSON：{exc}") from exc


def call_with_fallback(
    channels: list[dict],
    system: str,
    user_text: str,
    image_b64: str,
    temperature: float,
    max_tokens: Optional[int],
    timeout: float,
    cooldown_sec: float,
    parser: Callable[[dict], Any],
    log: Optional[Callable[[str], None]] = None,
    allow_outside_window: bool = False,
):
    enabled = [
        ch
        for ch in channels
        if ch.get("enabled", True) and ch.get("base_url") and ch.get("model_name")
    ]
    if not enabled:
        raise RuntimeError("没有启用的模型渠道，请先在控制台添加并启用至少一个渠道")
    ready = available_channels(enabled, allow_outside_window=allow_outside_window)
    if not ready:
        raise RuntimeError("当前时间段没有处于可用时段的模型渠道；请调整渠道可用时段，或手动确认后继续")
    n = len(ready)
    tried: set[int] = set()
    last_error: Optional[str] = None
    for _ in range(n):
        idx = _select_channel(ready, tried)
        if idx is None:
            break
        ch = ready[idx]
        cid = ch.get("id")
        tried.add(cid)
        label = channel_label(ch)
        try:
            eff_timeout = min(
                float(timeout),
                float(ch.get("timeout_sec") or timeout),
            )
            data = _post_chat(ch, system, user_text, image_b64, temperature, max_tokens, eff_timeout)
            parsed = parser(data)
            _mark_success(cid)
            return parsed, ch
        except Exception as exc:
            last_error = str(exc)
            _mark_failure(cid, label, last_error, cooldown_sec, log)
        finally:
            _release_channel(cid)
    raise RuntimeError(f"所有 {n} 个渠道均请求失败（最后错误：{last_error}）")


def test_channel(ch: dict, timeout: Optional[float] = None) -> dict:
    """Send a tiny generated image to one channel and report the reply/latency."""
    started = time.perf_counter()
    try:
        img = Image.new("RGB", (48, 48), (240, 240, 240))
        px = img.load()
        for x in range(48):
            for y in range(48):
                if 8 <= x < 40 and 8 <= y < 40:
                    px[x, y] = (30, 90, 160) if (x + y) % 8 else (220, 80, 40)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=85)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        system = "你是一个图像识别测试助手，只输出结果，不要解释。"
        user_text = "请看这张测试图，只回复两个字：正常。"
        t = timeout if timeout else min(60.0, float(ch.get("timeout_sec") or 60))
        data = _post_chat(ch, system, user_text, b64, 0.0, 16, t)
        content = extract_content(data).strip()
        return {
            "ok": True,
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
            "reply": content[:500],
        }
    except Exception as exc:
        return {
            "ok": False,
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
            "error": str(exc)[:800],
        }


# ---------------------------------------------------------------------------
# 图片预处理 / EXIF / 城市匹配
# ---------------------------------------------------------------------------


def encode_image_to_b64(path: Path, max_long_edge: int, quality: int) -> str:
    data = Path(path).read_bytes()
    try:
        img = Image.open(io.BytesIO(data))
        try:
            img = ImageOps.exif_transpose(img)
        except Exception:
            pass
        if img.mode in ("RGBA", "LA"):
            bg = Image.new("RGB", img.size, (255, 255, 255))
            bg.paste(img, mask=img.split()[-1])
            img = bg
        elif img.mode != "RGB":
            img = img.convert("RGB")
        try:
            w, h = img.size
            long_edge = max(w, h)
            if max_long_edge and long_edge > max_long_edge:
                scale = float(max_long_edge) / float(long_edge)
                new_w = max(1, int(round(w * scale)))
                new_h = max(1, int(round(h * scale)))
                img = img.resize((new_w, new_h), resample=Image.LANCZOS)
        except Exception:
            pass
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=int(quality), optimize=True)
        return base64.b64encode(out.getvalue()).decode("utf-8")
    except Exception:
        return base64.b64encode(data).decode("utf-8")


def _convert_gps_to_deg(value) -> Optional[float]:
    try:
        d, m, s = value
        return float(d[0]) / float(d[1]) + float(m[0]) / float(m[1]) / 60.0 + float(s[0]) / float(s[1]) / 3600.0
    except Exception:
        return None


def _exiftool_path() -> Optional[str]:
    return shutil.which("exiftool")


def read_gps_with_exiftool(path: Path) -> Optional[dict]:
    exe = _exiftool_path()
    if not exe:
        return None
    try:
        result = subprocess.run(
            [exe, "-n", "-json", str(path)],
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        )
    except Exception:
        return None
    try:
        data = json.loads(result.stdout)[0]
    except Exception:
        return None
    lat = data.get("GPSLatitude")
    lon = data.get("GPSLongitude")
    alt = data.get("GPSAltitude")
    if lat is None or lon is None:
        return None
    try:
        return {
            "lat": float(lat),
            "lon": float(lon),
            "alt": float(alt) if alt is not None else None,
        }
    except Exception:
        return None


def read_exif(path: Path) -> dict:
    info: dict = {}
    exif_obj = None
    exif_raw: dict = {}
    try:
        img = Image.open(path)
        try:
            width, height = img.size
            info["width"] = int(width)
            info["height"] = int(height)
            if width > height:
                info["orientation"] = "landscape"
            elif height > width:
                info["orientation"] = "portrait"
            else:
                info["orientation"] = "square"
        except Exception:
            pass
        exif_obj = img.getexif()
        if exif_obj:
            exif_raw = dict(exif_obj)
    except Exception:
        return info

    exif: dict = {}
    for tag_id, value in exif_raw.items():
        exif[ExifTags.TAGS.get(tag_id, tag_id)] = value

    info["datetime"] = exif.get("DateTimeOriginal") or exif.get("DateTime")
    info["make"] = exif.get("Make")
    info["model"] = exif.get("Model")
    info["iso"] = exif.get("ISOSpeedRatings") or exif.get("PhotographicSensitivity")
    info["exposure_time"] = exif.get("ExposureTime")
    info["f_number"] = exif.get("FNumber")
    info["focal_length"] = exif.get("FocalLength")

    if not info.get("datetime"):
        try:
            exif_ifd = exif_obj.get_ifd(ExifTags.IFD.Exif)
            if exif_ifd:
                dt = exif_ifd.get(0x9003)
                if dt:
                    info["datetime"] = dt
                if not info.get("iso"):
                    info["iso"] = exif_ifd.get(0x8827)
                if not info.get("exposure_time"):
                    info["exposure_time"] = exif_ifd.get(0x829A)
                if not info.get("f_number"):
                    info["f_number"] = exif_ifd.get(0x829D)
                if not info.get("focal_length"):
                    info["focal_length"] = exif_ifd.get(0x920A)
        except Exception:
            pass

    lat = lon = None
    for getter in ("ifd", "dict"):
        try:
            if getter == "ifd":
                gps_tags = {}
                gps_ifd = exif_obj.get_ifd(ExifTags.IFD.GPSInfo) if exif_obj else None
                if gps_ifd:
                    for k, v in gps_ifd.items():
                        gps_tags[ExifTags.GPSTAGS.get(k, k)] = v
            else:
                gps_info = exif.get("GPSInfo")
                gps_tags = {}
                if isinstance(gps_info, dict):
                    for k, v in gps_info.items():
                        gps_tags[ExifTags.GPSTAGS.get(k, k)] = v
            if not gps_tags:
                continue
            lat_ref = gps_tags.get("GPSLatitudeRef")
            lat_raw = gps_tags.get("GPSLatitude")
            lon_ref = gps_tags.get("GPSLongitudeRef")
            lon_raw = gps_tags.get("GPSLongitude")
            if lat_raw and lat_ref:
                lat = _convert_gps_to_deg(lat_raw)
                if lat is not None and str(lat_ref).upper().startswith("S"):
                    lat = -lat
            if lon_raw and lon_ref:
                lon = _convert_gps_to_deg(lon_raw)
                if lon is not None and str(lon_ref).upper().startswith("W"):
                    lon = -lon
            if lat is not None and lon is not None:
                break
        except Exception:
            continue

    info["gps_lat"] = lat
    info["gps_lon"] = lon
    if info.get("gps_lat") is None or info.get("gps_lon") is None:
        gps = read_gps_with_exiftool(path)
        if gps is not None:
            info["gps_lat"] = gps["lat"]
            info["gps_lon"] = gps["lon"]
            if gps.get("alt") is not None:
                info["gps_alt"] = gps["alt"]
    return info


def normalize_exif_date(value: Any) -> str:
    if not value:
        return ""
    m = re.match(r"(\d{4})[:\-/](\d{2})[:\-/](\d{2})", str(value).strip())
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    return ""


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return r * c


class CityIndex:
    def __init__(self, csv_path: Path):
        self.csv_path = csv_path
        self._lock = threading.Lock()
        self._cities: Optional[list[tuple[float, float, str, str]]] = None
        self._grids: dict[float, dict] = {}

    def _load_cities(self):
        if self._cities is not None:
            return self._cities
        with self._lock:
            if self._cities is not None:
                return self._cities
            import csv

            if not self.csv_path.exists():
                self._cities = []
                return self._cities
            cities: list[tuple[float, float, str, str]] = []
            with self.csv_path.open("r", encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f):
                    try:
                        lat = float((row.get("lat") or "").strip())
                        lon = float((row.get("lon") or "").strip())
                    except Exception:
                        continue
                    cities.append(
                        (
                            lat,
                            lon,
                            (row.get("name_zh") or "").strip(),
                            (row.get("name_en") or "").strip(),
                        )
                    )
            self._cities = cities
            return cities

    def _grid(self, grid_deg: float):
        if grid_deg in self._grids:
            return self._grids[grid_deg]
        cities = self._load_cities()
        grid: dict[tuple[int, int], list[int]] = {}
        for idx, (lat, lon, _zh, _en) in enumerate(cities):
            key = (int(math.floor(lat / grid_deg)), int(math.floor(lon / grid_deg)))
            grid.setdefault(key, []).append(idx)
        self._grids[grid_deg] = grid
        return grid

    def resolve(self, lat: float, lon: float, grid_deg: float, max_km: float) -> str:
        cities = self._load_cities()
        if not cities:
            return ""
        try:
            grid_deg = float(grid_deg) or 1.0
            grid = self._grid(grid_deg)
            gx = int(math.floor(float(lat) / grid_deg))
            gy = int(math.floor(float(lon) / grid_deg))

            def collect(radius: int) -> list[int]:
                out: list[int] = []
                for dx in range(-radius, radius + 1):
                    for dy in range(-radius, radius + 1):
                        bucket = grid.get((gx + dx, gy + dy))
                        if bucket:
                            out.extend(bucket)
                return out

            cand = collect(1) or collect(2)
            if not cand:
                return ""
            best_idx = None
            best_dist = float("inf")
            for idx in cand:
                clat, clon, _zh, _en = cities[idx]
                dist = haversine_km(float(lat), float(lon), clat, clon)
                if dist < best_dist:
                    best_dist = dist
                    best_idx = idx
            if best_idx is None or best_dist > float(max_km):
                return ""
            _lat, _lon, zh, en = cities[best_idx]
            return zh or en or ""
        except Exception:
            return ""


_CITY_INDEX = CityIndex(config.CITY_CSV)


# ---------------------------------------------------------------------------
# 扫描与同步
# ---------------------------------------------------------------------------


def _parse_capture_datetime(value: Any) -> Optional[float]:
    if not value:
        return None
    raw = str(value).strip()
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(raw[:19], fmt).timestamp()
        except ValueError:
            pass
    return None


def photo_signature(path: Path) -> dict:
    """Cheap scan-time metadata: content hash, dHash, sharpness and capture time.

    The content hash is always computed; image-derived fields degrade to NULL
    for files Pillow cannot decode.  capture_ts falls back to file mtime so
    bursts without EXIF timestamps can still be grouped.
    """
    try:
        digest = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(chunk)
        content_hash = digest.hexdigest()
    except OSError:
        content_hash = None
    try:
        stat = path.stat()
        fallback_ts = float(stat.st_mtime)
    except OSError:
        fallback_ts = None
    perceptual_hash = None
    sharpness = None
    capture_ts = fallback_ts
    try:
        with Image.open(path) as opened:
            try:
                exif = opened.getexif()
                raw_dt = exif.get(36867) or exif.get(306)
                if not raw_dt:
                    try:
                        exif_ifd = exif.get_ifd(ExifTags.IFD.Exif)
                        if exif_ifd:
                            raw_dt = exif_ifd.get(0x9003)
                    except Exception:
                        pass
                parsed_ts = _parse_capture_datetime(raw_dt)
                if parsed_ts is not None:
                    capture_ts = parsed_ts
            except Exception:
                pass
            # dHash and sharpness only need a roughly 1024px working copy.
            # JPEG draft decoding avoids loading full 24MP+ images just to
            # shrink them here (HEIC/PNG simply ignore draft()).
            try:
                opened.draft("RGB", (1024, 1024))
            except Exception:
                pass
            img = ImageOps.exif_transpose(opened)
            if max(img.size) > 1024:
                img.thumbnail((1024, 1024), Image.LANCZOS)
            if img.mode != "RGB":
                img = img.convert("RGB")
            gray = img.convert("L")
            small = gray.resize((9, 8), Image.LANCZOS)
            pixels = list(small.getdata())
            bits = 0
            for y in range(8):
                row = y * 9
                for x in range(8):
                    bits = (bits << 1) | (1 if pixels[row + x] > pixels[row + x + 1] else 0)
            perceptual_hash = f"{bits:016x}"
            edge_source = gray.copy()
            edges = edge_source.filter(ImageFilter.FIND_EDGES)
            sharpness = float(ImageStat.Stat(edges).var[0])
    except Exception:
        pass
    return {
        "content_hash": content_hash,
        "perceptual_hash": perceptual_hash,
        "sharpness": sharpness,
        "capture_ts": capture_ts,
    }


def scan_album_files(album: dict, scan_settings: dict) -> list[dict]:
    root = Path(str(album["path"]))
    if not root.exists():
        raise FileNotFoundError(f"相册目录不存在: {root}")
    if not root.is_dir():
        raise NotADirectoryError(f"不是目录: {root}")

    raw_exts = album.get("extensions") if album.get("extensions") else scan_settings.get("extensions") or []
    exts = {str(e).lower() if str(e).startswith(".") else "." + str(e).lower() for e in raw_exts if str(e).strip()}
    recursive = bool(album.get("recursive", scan_settings.get("recursive", True)))
    skip_screenshots = bool(album.get("skip_screenshots", scan_settings.get("skip_screenshots", True)))
    patterns = [str(p).lower() for p in (scan_settings.get("exclude_patterns") or []) if str(p).strip()]
    if skip_screenshots and "screenshot" not in patterns:
        patterns.append("screenshot")

    iterator = root.rglob("*") if recursive else root.iterdir()
    files: list[dict] = []
    for p in iterator:
        try:
            if not p.is_file():
                continue
            if p.suffix.lower() not in exts:
                continue
            s = str(p)
            low = s.lower()
            if any(pat in low for pat in patterns):
                continue
            st = p.stat()
            files.append(
                {
                    "path": s,
                    "filename": p.name,
                    "size": int(st.st_size),
                    "mtime": float(st.st_mtime),
                }
            )
        except OSError:
            continue
    files.sort(key=lambda x: x["path"])
    return files


def sync_album(
    album: dict,
    scan_settings: dict,
    cleanup_deleted: bool = True,
    *,
    progress: Optional[Callable[[int, int], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    batch_size: int = 32,
) -> dict:
    """Upsert scanned files into photos table; optionally delete vanished records.

    Files are processed in small committed batches so a growing album can be
    cancelled and, crucially, newly inserted rows become visible to FaceManager
    before the whole scan finishes.  The expensive SHA/dHash/sharpness work is
    done outside the short database transactions.
    """
    from psycopg2.extras import RealDictCursor

    files = scan_album_files(album, scan_settings)
    found = {f["path"] for f in files}
    total_files = len(files)
    added = changed = removed = 0
    changed_ids: list[int] = []
    thumb_names: list[str] = []
    cancelled = False
    processed = 0
    batch_size = max(1, int(batch_size or 32))
    if progress:
        try:
            progress(0, total_files)
        except Exception:
            logger.exception("album scan progress callback failed")

    for start in range(0, total_files, batch_size):
        if cancel_check and cancel_check():
            cancelled = True
            break
        chunk = files[start : start + batch_size]
        with db.conn() as c:
            cur = c.cursor(cursor_factory=RealDictCursor)
            cur.execute(
                "SELECT id, path, file_size, file_mtime, content_hash, perceptual_hash, sharpness, capture_ts "
                "FROM photos WHERE album_id = %s AND path = ANY(%s)",
                (album["id"], [f["path"] for f in chunk]),
            )
            existing = {r["path"]: r for r in cur.fetchall()}

        prepared = []
        for f in chunk:
            if cancel_check and cancel_check():
                cancelled = True
                break
            row = existing.get(f["path"])
            changed_file = bool(row is not None and (
                int(row["file_size"]) != f["size"] or abs(float(row["file_mtime"]) - f["mtime"]) > 0.001
            ))
            needs_signature = row is None or changed_file or not row.get("content_hash")
            signature = photo_signature(Path(f["path"])) if needs_signature else None
            prepared.append((f, row, changed_file, signature))
        if not prepared:
            break

        batch_changed: list[int] = []
        with db.conn() as c:
            cur = c.cursor(cursor_factory=RealDictCursor)
            for f, row, changed_file, signature in prepared:
                if row is None:
                    cur.execute(
                        "INSERT INTO photos(album_id, path, filename, file_size, file_mtime, status, "
                        "content_hash, perceptual_hash, sharpness, capture_ts) "
                        "VALUES (%s, %s, %s, %s, %s, 'pending', %s, %s, %s, %s)",
                        (
                            album["id"], f["path"], f["filename"], f["size"], f["mtime"],
                            (signature or {}).get("content_hash"),
                            (signature or {}).get("perceptual_hash"),
                            (signature or {}).get("sharpness"),
                            (signature or {}).get("capture_ts"),
                        ),
                    )
                    added += 1
                elif changed_file:
                    cur.execute(
                        "UPDATE photos SET filename=%s, file_size=%s, file_mtime=%s, status='pending', "
                        "attempts=0, error=NULL, face_status='pending', face_attempts=0, face_error=NULL, "
                        "face_count=0, face_recognized_at=NULL, content_hash=%s, perceptual_hash=%s, "
                        "sharpness=%s, capture_ts=%s, updated_at=now() WHERE id=%s",
                        (
                            f["filename"], f["size"], f["mtime"],
                            (signature or {}).get("content_hash"),
                            (signature or {}).get("perceptual_hash"),
                            (signature or {}).get("sharpness"),
                            (signature or {}).get("capture_ts"),
                            row["id"],
                        ),
                    )
                    batch_changed.append(int(row["id"]))
                    changed += 1
                elif signature is not None and (
                    row.get("perceptual_hash") != signature.get("perceptual_hash")
                    or row.get("sharpness") != signature.get("sharpness")
                    or row.get("capture_ts") != signature.get("capture_ts")
                ):
                    cur.execute(
                        "UPDATE photos SET content_hash=%s, perceptual_hash=%s, sharpness=%s, capture_ts=%s, "
                        "updated_at=now() WHERE id=%s",
                        (
                            signature.get("content_hash"), signature.get("perceptual_hash"),
                            signature.get("sharpness"), signature.get("capture_ts"), row["id"],
                        ),
                    )
            if batch_changed:
                cur.execute("SELECT thumb_name FROM faces WHERE photo_id = ANY(%s)", (batch_changed,))
                thumb_names.extend([r["thumb_name"] for r in cur.fetchall() if r["thumb_name"]])
                cur.execute("DELETE FROM faces WHERE photo_id = ANY(%s)", (batch_changed,))
                changed_ids.extend(batch_changed)
        processed += len(prepared)
        if progress:
            try:
                progress(processed, total_files)
            except Exception:
                logger.exception("album scan progress callback failed")
        if cancelled:
            break

    if not cancelled and cleanup_deleted and found:
        with db.conn() as c:
            cur = c.cursor(cursor_factory=RealDictCursor)
            cur.execute("SELECT id, path FROM photos WHERE album_id = %s", (album["id"],))
            existing = [(r["id"], r["path"]) for r in cur.fetchall()]
            to_delete = [pid for pid, p in existing if p not in found]
            for i in range(0, len(to_delete), 1000):
                chunk_ids = to_delete[i : i + 1000]
                cur.execute("SELECT thumb_name FROM faces WHERE photo_id = ANY(%s)", (chunk_ids,))
                thumb_names.extend([r["thumb_name"] for r in cur.fetchall() if r["thumb_name"]])
                cur.execute("DELETE FROM photos WHERE id = ANY(%s)", (chunk_ids,))
            removed = len(to_delete)
        # last_scan is updated below only for a complete scan.

    if not cancelled:
        with db.conn() as c:
            cur = c.cursor()
            cur.execute(
                "UPDATE albums SET last_scan_at = now(), last_scan_found = %s WHERE id = %s",
                (total_files, album["id"]),
            )
        try:
            db.recompute_photo_groups()
        except Exception:
            logger.exception("failed to recompute duplicate/burst groups")
    if thumb_names:
        for name in thumb_names:
            try:
                p = config.FACE_THUMB_DIR / name
                if p.exists():
                    p.unlink()
            except Exception:
                pass
    if thumb_names or changed_ids:
        faces.invalidate_index()
    return {
        "found": total_files, "added": added, "changed": changed,
        "removed": removed, "cancelled": cancelled,
    }


def select_targets(kind: str, album_ids: Optional[list[int]], force: bool, analysis_settings: dict) -> list[dict]:
    from psycopg2.extras import RealDictCursor

    where: list[str] = ["duplicate_of IS NULL"]
    params: list[Any] = []
    if album_ids:
        where.append("album_id = ANY(%s)")
        params.append(list(album_ids))

    if not (force or kind == "full"):
        if analysis_settings.get("retry_failed", True):
            where.append("(status = 'pending' OR (status = 'failed' AND attempts < %s))")
            params.append(int(analysis_settings.get("max_attempts", 3)))
        else:
            where.append("status = 'pending'")
    sql = "SELECT id, album_id, path, filename FROM photos"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY album_id, path"
    with db.conn() as c:
        cur = c.cursor(cursor_factory=RealDictCursor)
        cur.execute(sql, params)
        return [dict(r) for r in cur.fetchall()]


# ---------------------------------------------------------------------------
# 分析单张照片
# ---------------------------------------------------------------------------


def _sanitize(obj: Any) -> Any:
    try:
        return json.loads(json.dumps(obj, ensure_ascii=False, default=str))
    except Exception:
        return {}


def _to_int(v) -> Optional[int]:
    try:
        return int(v) if v is not None else None
    except Exception:
        return None


def _to_float(v) -> Optional[float]:
    try:
        return float(v) if v is not None else None
    except Exception:
        return None


def analyze_photo(path: Path, settings: dict, channels: list[dict],
                  log: Optional[Callable[[str], None]] = None, face_context: str = "",
                  score_cap: Optional[float] = None,
                  allow_outside_window: bool = False) -> dict:
    """Full analysis for one photo: scoring VLM + optional side caption VLM + EXIF/city."""
    started = time.perf_counter()
    analysis = settings["analysis"]
    scoring = settings["scoring"]
    prompts = settings["prompts"]
    b64 = encode_image_to_b64(path, int(analysis.get("vlm_max_long_edge") or 2560), int(analysis.get("jpeg_quality") or 92))
    exif_info = read_exif(path)
    timeout = float(analysis.get("timeout_sec") or 600)
    cooldown = float(analysis.get("failover_cooldown_sec") or 0)
    scoring_user = prompts.get("scoring_user") or ""
    if face_context:
        scoring_user = f"{scoring_user}\n\n{face_context}"

    raw_result, channel = call_with_fallback(
        channels,
        prompts.get("scoring_system") or "",
        scoring_user,
        b64,
        temperature=float(analysis.get("temperature_main", 0.2)),
        max_tokens=None,
        timeout=timeout,
        cooldown_sec=cooldown,
        parser=lambda data: parse_json_object(extract_content(data)),
        log=log,
        allow_outside_window=allow_outside_window,
    )

    caption = str(raw_result.get("caption", "") or "").strip()
    ptype = str(raw_result.get("type", "") or "").strip()
    try:
        memory_score = float(raw_result.get("memory_score", 0.0))
    except Exception:
        memory_score = 0.0
    try:
        beauty_score = float(raw_result.get("beauty_score", 0.0))
    except Exception:
        beauty_score = 0.0
    memory_score = max(0.0, min(100.0, memory_score))
    beauty_score = max(0.0, min(100.0, beauty_score))
    reason = str(raw_result.get("reason", "") or "").strip()

    side_caption = None
    side_ch = None
    if analysis.get("side_caption_enabled", True):
        try:
            side_text, side_ch = call_with_fallback(
                channels,
                prompts.get("side_system") or "",
                prompts.get("side_user") or "",
                b64,
                temperature=float(analysis.get("temperature_side", 0.7)),
                max_tokens=int(analysis.get("side_caption_max_tokens", 64)),
                timeout=min(timeout, 120.0),
                cooldown_sec=cooldown,
                parser=lambda data: extract_content(data).strip().strip("“”\"'"),
                log=log,
                allow_outside_window=allow_outside_window,
            )
            side_caption = (side_text or "").strip() or None
        except Exception as exc:
            side_caption = None
            if log:
                log(f"一句话文案生成失败（不影响打分入库）：{exc}")

    exif_datetime = exif_info.get("datetime")
    lat = exif_info.get("gps_lat")
    lon = exif_info.get("gps_lon")
    if lat is not None and lon is not None:
        try:
            distance = haversine_km(float(lat), float(lon), float(scoring.get("home_lat", 22.543096)), float(scoring.get("home_lon", 114.057865)))
            if distance > float(scoring.get("home_radius_km", 60.0)):
                memory_score = min(memory_score + float(scoring.get("travel_bonus", 5.0)), 100.0)
        except Exception:
            pass
        exif_city = _CITY_INDEX.resolve(
            float(lat),
            float(lon),
            float(scoring.get("city_grid_deg", 1.0) or 1.0),
            float(scoring.get("city_max_distance_km", 100.0) or 100.0),
        )
    else:
        exif_city = ""

    if score_cap is not None:
        memory_score = min(memory_score, float(score_cap))

    channel_name = channel.get("name") or channel.get("model_name") or ""
    record = {
        "caption": caption,
        "type": ptype,
        "memory_score": round(memory_score, 2),
        "beauty_score": round(beauty_score, 2),
        "reason": reason,
        "side_caption": side_caption,
        "width": _to_int(exif_info.get("width")),
        "height": _to_int(exif_info.get("height")),
        "orientation": exif_info.get("orientation"),
        "exif_json": _sanitize(exif_info),
        "raw_json": _sanitize(raw_result),
        "exif_datetime": str(exif_datetime) if exif_datetime is not None else None,
        "exif_date": normalize_exif_date(exif_datetime),
        "exif_make": exif_info.get("make"),
        "exif_model": exif_info.get("model"),
        "exif_iso": _to_int(exif_info.get("iso")),
        "exif_exposure_time": _to_float(exif_info.get("exposure_time")),
        "exif_f_number": _to_float(exif_info.get("f_number")),
        "exif_focal_length": _to_float(exif_info.get("focal_length")),
        "exif_gps_lat": _to_float(exif_info.get("gps_lat")),
        "exif_gps_lon": _to_float(exif_info.get("gps_lon")),
        "exif_gps_alt": _to_float(exif_info.get("gps_alt")),
        "exif_city": exif_city,
        "model_used": channel_name,
        "side_model_used": (side_ch.get("name") or side_ch.get("model_name")) if side_ch else None,
        "cost_seconds": round(time.perf_counter() - started, 3),
    }
    return record


def channel_timeout(channels: list[dict]) -> float:
    """Return the max configured timeout among enabled channels (per-channel not used by requests)."""
    vals = [float(ch.get("timeout_sec") or 0) for ch in channels if ch.get("enabled", True)]
    vals = [v for v in vals if v > 0]
    return max(vals) if vals else 600.0
