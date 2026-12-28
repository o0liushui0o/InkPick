#!/usr/bin/env python3
"""Pure-Python selftest for InkPick's picture-frame logic.

Run inside the application image:
    docker run --rm --entrypoint python inkpick:latest /app/scripts/inkframe_selftest.py
No database or network is needed.
"""
from __future__ import annotations

import datetime as dt
import io
import random
import sys
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import analyzer
import inkframe


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError("FAIL: " + msg)
    print("[PASS]", msg, flush=True)


def main() -> None:
    random.seed(1)
    items = []
    for i, (md, score) in enumerate([
        ("12-27", 80.0), ("12-27", 70.0), ("12-26", 90.0),
        ("11-01", 60.0), ("12-27", 75.0), ("12-28", 70.0),
    ]):
        d = dt.date.fromisoformat("2024-" + md)
        items.append({
            "id": i + 1, "md": md, "memory": score,
            "exif_date": d.isoformat(), "filename": f"p{i + 1}.jpg",
            "path": f"/tmp/p{i + 1}.jpg", "side_caption": "测试文案",
            "exif_city": "深圳", "exif_gps_lat": None, "exif_gps_lon": None,
        })
    primary, info = inkframe._select_primary(items, dt.date(2026, 12, 27), 70.0, 5)
    ids = {p["id"] for p in primary}
    check(info["used_md"] == "12-27" and info["day_offset"] == 0, "selection matches target month-day")
    check(1 in ids and 5 in ids, "candidates above the threshold are included")
    # InkTime fills a short primary pool with the remaining high-scoring photos
    # of the same month-day, even if the fill photo is at/below the threshold.
    check(2 in ids, "short candidate pool is filled from the same month-day")
    check(info["candidate_count"] == 2, "threshold comparison is strict >")
    check(3 not in ids, "selection does not switch to an earlier day when target has candidates")
    check(len(primary) == 3, "selection returns available candidates up to requested count")
    check(not info["fallback_global"], "month-day branch is not marked as global fallback")

    _, info2 = inkframe._select_primary(items, dt.date(2026, 12, 28), 70.0, 5)
    check(info2["used_md"] == "12-27" and info2["day_offset"] == -1, "missing/threshold-only month-day backtracks one day")
    _, info_strict = inkframe._select_primary(items, dt.date(2026, 12, 29), 70.0, 5)
    check(info_strict["used_md"] == "12-27" and info_strict["day_offset"] == -2, "a day with only a score equal to the threshold is skipped")

    primary3, info3 = inkframe._select_primary(items, dt.date(2026, 12, 27), 100.0, 5)
    check(info3["fallback_global"] is True and len(primary3) == 5, "global fallback picks highest memories")
    check(
        [p["memory"] for p in primary3] == [90.0, 80.0, 75.0, 70.0, 70.0],
        "global fallback ordering is descending memory",
    )

    attempts, info4 = inkframe.build_candidate_list(dt.date(2026, 12, 27), items, 70.0, 5)
    check(len(attempts) >= 3 and attempts[0]["id"] in ids, "attempt order starts with a primary candidate")
    check(len(info4.get("primary_ids", [])) == 3, "candidate metadata records the primary pool")

    burst_items = [
        {"id": 10, "burst_group": "b:10", "beauty_score": 80.0, "sharpness": 100.0, "memory_score": 75.0, "face_count": 2},
        {"id": 11, "burst_group": "b:10", "beauty_score": 90.0, "sharpness": 50.0, "memory_score": 75.0, "face_count": 2},
        {"id": 12, "burst_group": "b:10", "beauty_score": 90.0, "sharpness": 200.0, "memory_score": 75.0, "face_count": 2},
        {"id": 13, "burst_group": "b:13", "beauty_score": 50.0, "sharpness": 20.0, "memory_score": 60.0, "face_count": 1},
        {"id": 14, "burst_group": None, "beauty_score": 40.0, "sharpness": 10.0, "memory_score": 50.0, "face_count": 0},
    ]
    check(
        inkframe._burst_representatives(burst_items) == {12, 13, 14},
        "burst groups keep only the best beauty/sharpness representative",
    )

    check(
        set(inkframe.E6_NIBBLES) == {0, 1, 2, 3, 5, 6} and inkframe.BIN_BYTES == 192000,
        "Waveshare E6 4bpp geometry and nibble values",
    )

    rules = analyzer.parse_availability_rules("1-5 18:00-09:00\n6-7 00:00-24:00")
    check(len(rules) == 2 and rules[0]["days"] == [1, 2, 3, 4, 5], "multiple availability rules parse")
    check(
        analyzer.channel_available({"availability": rules}, dt.datetime(2026, 12, 28, 19, 0))
        and analyzer.channel_available({"availability": rules}, dt.datetime(2026, 12, 29, 8, 30)),
        "weekday evening and cross-midnight windows are available",
    )
    check(
        not analyzer.channel_available({"availability": rules}, dt.datetime(2026, 12, 29, 10, 0)),
        "availability window is enforced outside its range",
    )
    check(
        analyzer.channel_available({"availability": rules}, dt.datetime(2026, 12, 27, 3, 0)),
        "weekend all-day rule is available",
    )
    white = bytes([0x11]) * inkframe.BIN_BYTES
    check(len(white) == 192000 and set(white) == {0x11}, "all-white 4bpp bytes are 192000 packed pixels")
    decoded_white = inkframe.decode_e6_bin(white)
    check(decoded_white.size == (480, 800) and decoded_white.getpixel((0, 0)) == (255, 255, 255), "all-white .bin decodes to white")

    box = inkframe._fit_box_to_ratio((0.1, 0.1, 0.3, 0.9), 480 / 700)
    check(abs(box[2] / box[3] - 480 / 700) < 1e-6, "crop box is fitted to 480:700")
    wide = Image.new("RGB", (1000, 500), (255, 255, 255))
    cbox = inkframe._center_crop_box(wide)
    check(
        abs((cbox[2] * 1000) / (cbox[3] * 500) - 480 / 700) < 1e-6
        and abs(cbox[0] - 0.49 * (1 - cbox[2])) < 1e-6,
        "Spectra v2 fixed center crop is 1x cover at x=0.49",
    )
    check(inkframe._parse_crop_box([0.1, 0.2, 0.5, 0.7], (1000, 1000)) is not None, "normalized AI crop parses")
    check(inkframe._parse_crop_box([100, 200, 250, 350], (1000, 1000)) is not None, "pixel AI crop parses")
    check(inkframe._parse_crop_box(None, (1000, 1000)) is None, "missing AI crop is rejected")

    settings = {"dither_dbs": True, "viewing_distance_cm": 80.0, "font_path": ""}
    crop = Image.new("RGB", (480, 700), (255, 255, 255))
    for y in range(100, 600):
        for x in range(0, 480, 8):
            crop.paste(((x * 255 // 480), 100, 255 - (x * 255 // 480)), (x, y, min(x + 8, 480), min(y + 1, 700)))
    item = {
        "side_caption": "测试文案：这是电子相框的裁剪与抖动输出。",
        "exif_date": "2024-05-20",
        "exif_city": "深圳",
        "exif_gps_lat": 22.543096,
        "exif_gps_lon": 114.057865,
    }
    bin_data, preview, final_image = inkframe._render_final(item, crop, settings)
    check(len(bin_data) == 192000, "rendered .bin is 192000 bytes")
    check(final_image.size == (480, 800), "rendered preview is 480x800")
    nibbles = set()
    for b in bin_data:
        nibbles.add(b >> 4)
        nibbles.add(b & 0x0F)
    check(nibbles <= {0, 1, 2, 3, 5, 6}, "rendered .bin uses only E6 nibbles")
    check(preview.startswith(b"\x89PNG\r\n\x1a\n"), "rendered preview is PNG")
    decoded = inkframe.decode_e6_bin(bin_data)
    # The photo area and footer should be rendered from the same palette.
    diff = sum(1 for a, b in zip(decoded.getdata(), final_image.getdata()) if a != b)
    check(diff == 0, f"decoded .bin matches preview pixels (diff={diff})")
    out = Path("/tmp/inkframe-selftest.png")
    final_image.save(out)
    print(f"preview saved: {out}", flush=True)

    # End-to-end generation flow with a fake AI checker: center crop fails once,
    # recrop succeeds.  First build a real source image so Pillow exercises the
    # same path as production.
    src_path = Path("/tmp/inkframe-selftest-src.jpg")
    src_image = crop.resize((640, 480))
    src_image.save(src_path, "JPEG", quality=90)
    signature = analyzer.photo_signature(src_path)
    check(
        bool(signature.get("content_hash")) and len(signature["content_hash"]) == 64
        and bool(signature.get("perceptual_hash")) and len(signature["perceptual_hash"]) == 16
        and signature.get("sharpness") is not None and signature.get("capture_ts") is not None,
        "scan signature provides SHA-256, dHash, sharpness and capture time",
    )
    fake_item = {
        "id": 1, "filename": src_path.name, "path": str(src_path),
        "memory": 90.0, "exif_date": "2024-05-20", "md": "05-20",
        "side_caption": "测试文案", "exif_city": "深圳",
        "exif_gps_lat": None, "exif_gps_lon": None,
    }
    fake_settings = {
        "analysis": {},
        "photo_frame": {
            "candidate_count": 5, "memory_threshold": 70.0,
            "viewing_distance_cm": 80.0, "dither_dbs": False, "ai_crop_check": True, "font_path": "",
        },
    }
    original_items = inkframe._photo_items
    original_check = inkframe._ai_crop_check
    checks = []

    def recrop_check(original, cropped, settings, allow_outside_window=False):
        checks.append(len(checks))
        if len(checks) == 1:
            return {"ok": False, "reason": "主体偏右", "crop": (0.25, 0.1, 0.45, 0.7), "model": "fake"}
        return {"ok": True, "reason": "重裁后完整", "crop": None, "model": "fake"}

    try:
        inkframe._photo_items = lambda: [fake_item]
        inkframe._ai_crop_check = recrop_check
        result = inkframe.generate_for_date(dt.date(2026, 12, 27), fake_settings)
        check(result["crop_json"]["method"] == "ai", "AI-requested recrop is applied")
        check(len(result["ai_json"]) == 2 and len(checks) == 2, "recrop is verified by a second AI check")
        check(result["ai_json"][0]["ok"] is False and result["ai_json"][1]["ok"] is True, "both AI verdicts are stored")

        def reject_check(original, cropped, settings, allow_outside_window=False):
            return {"ok": False, "reason": "主要人物仍被切断", "crop": (0.2, 0.1, 0.5, 0.7), "model": "fake"}

        inkframe._ai_crop_check = reject_check
        try:
            inkframe.generate_for_date(dt.date(2026, 12, 27), fake_settings)
            raise AssertionError("FAIL: all-rejected candidates should raise FrameError")
        except inkframe.FrameError:
            print("[PASS] a photo that still fails the second AI check is discarded", flush=True)
    finally:
        inkframe._photo_items = original_items
        inkframe._ai_crop_check = original_check

    print("INKFRAME SELFTEST PASSED", flush=True)


if __name__ == "__main__":
    main()
