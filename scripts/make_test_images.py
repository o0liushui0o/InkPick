#!/usr/bin/env python3
"""Generate test photos with EXIF/GPS inside the InkPick image (Pillow + exiftool)."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw


def make_image(path: Path, c1: tuple, c2: tuple, label: str) -> None:
    img = Image.new("RGB", (640, 480), c1)
    draw = ImageDraw.Draw(img)
    for y in range(480):
        t = y / 480.0
        color = tuple(int(c1[i] * (1 - t) + c2[i] * t) for i in range(3))
        draw.line([(0, y), (640, y)], fill=color)
    draw.rectangle([36, 36, 604, 444], outline=(255, 255, 255), width=4)
    draw.text((70, 210), label, fill=(255, 255, 255))
    img.save(path, "JPEG", quality=92)


def set_exif(path: Path, **fields) -> None:
    cmd = ["exiftool", "-overwrite_original"]
    for k, v in fields.items():
        cmd.append(f"-{k}={v}")
    cmd.append(str(path))
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print(f"[warn] exiftool failed for {path}: {r.stderr.strip()}", flush=True)


def main() -> None:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else "/albums")
    family = root / "test_family"
    trip = root / "test_trip"
    family.mkdir(parents=True, exist_ok=True)
    trip.mkdir(parents=True, exist_ok=True)

    f1 = family / "family1.jpg"
    make_image(f1, (40, 90, 160), (230, 170, 90), "InkPick test family 1")
    set_exif(
        f1,
        DateTimeOriginal="2024:05:20 10:00:00",
        CreateDate="2024:05:20 10:00:00",
        Make="InkPickTest",
        Model="MockCam",
        ISO=200,
        FNumber=2.8,
        ExposureTime="1/125",
        FocalLength=35,
        GPSLatitude=22.543096,
        GPSLatitudeRef="N",
        GPSLongitude=114.057865,
        GPSLongitudeRef="E",
    )

    f2 = family / "family2.jpg"
    make_image(f2, (60, 120, 90), (200, 200, 120), "InkPick test family 2")
    set_exif(
        f2,
        DateTimeOriginal="2023:12:01 08:00:00",
        Make="InkPickTest",
        Model="MockCam",
        ISO=100,
    )

    f3 = family / "family3.png"
    Image.new("RGB", (320, 240), (120, 90, 160)).save(f3, "PNG")

    shot = family / "screenshot_ignore.png"
    Image.new("RGB", (200, 120), (30, 30, 30)).save(shot, "PNG")

    t1 = trip / "trip1.jpg"
    make_image(t1, (150, 60, 60), (240, 200, 80), "InkPick test trip 1")
    set_exif(
        t1,
        DateTimeOriginal="2024:06:01 09:30:00",
        CreateDate="2024:06:01 09:30:00",
        Make="InkPickTest",
        Model="MockCam",
        ISO=100,
        GPSLatitude=39.9042,
        GPSLatitudeRef="N",
        GPSLongitude=116.4074,
        GPSLongitudeRef="E",
    )

    t2 = trip / "trip2.jpg"
    make_image(t2, (30, 80, 130), (120, 190, 230), "InkPick test trip 2")
    set_exif(
        t2,
        DateTimeOriginal="2024:07:15 18:45:00",
        Make="InkPickTest",
        Model="MockCam",
        ISO=400,
        GPSLatitude=31.2304,
        GPSLatitudeRef="N",
        GPSLongitude=121.4737,
        GPSLongitudeRef="E",
    )

    print(f"[test-images] created in {family} and {trip}", flush=True)


if __name__ == "__main__":
    main()
