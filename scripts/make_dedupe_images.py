#!/usr/bin/env python3
"""Generate exact-duplicate and burst fixtures for the e2e dedupe tests."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageEnhance, ImageFilter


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
    source = root / "test_family" / "family1.jpg"
    target = root / "test_dedupe"
    target.mkdir(parents=True, exist_ok=True)
    # Exact byte-for-byte duplicate of an already analysed photo.
    shutil.copyfile(source, target / "dup_family1.jpg")
    # Similar frames with the same capture time; different content => burst group.
    base = Image.open(source).convert("RGB")
    variants = [
        ("burst_1.jpg", ImageEnhance.Brightness(base).enhance(1.01), 1.0),
        ("burst_2.jpg", ImageEnhance.Brightness(base).enhance(1.04), 1.0),
        ("burst_3.jpg", ImageEnhance.Contrast(base).enhance(1.06), 1.4),
    ]
    for name, img, blur in variants:
        if blur:
            img = img.filter(ImageFilter.GaussianBlur(radius=blur))
        path = target / name
        img.save(path, "JPEG", quality=92)
        set_exif(
            path,
            DateTimeOriginal="2024:05:20 10:00:00",
            CreateDate="2024:05:20 10:00:00",
            Make="InkPickTest",
            Model="MockCam",
            ISO=200,
        )


if __name__ == "__main__":
    main()
