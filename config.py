from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://inkpick:inkpick@db:5432/inkpick"
)
DATA_DIR = Path(os.environ.get("INKPICK_DATA_DIR", "/data"))
ALBUMS_DIR = Path(os.environ.get("INKPICK_ALBUMS_DIR", "/albums"))
ADMIN_PASSWORD = os.environ.get("INKPICK_ADMIN_PASSWORD", "") or ""
SECRET_KEY = os.environ.get("INKPICK_SECRET_KEY", "") or ""
ALLOW_ANY_ALBUM_PATH = os.environ.get("INKPICK_ALLOW_ANY_ALBUM_PATH", "0") == "1"
SCHEDULER_TICK_SECONDS = float(os.environ.get("INKPICK_SCHEDULER_TICK_SECONDS", "30"))
DISABLE_BACKGROUND = os.environ.get("INKPICK_DISABLE_BACKGROUND", "0") == "1"

PORT = int(os.environ.get("INKPICK_PORT", "8765"))
APP_NAME = "InkPick"
APP_NAME_ZH = "墨选"
APP_VERSION = "1.1.0"

CITY_CSV = BASE_DIR / "data" / "world_cities_zh.csv"
DEFAULT_PROMPTS_FILE = BASE_DIR / "data" / "default_prompts.json"

LOG_DIR = DATA_DIR / "logs"
THUMB_DIR = DATA_DIR / "thumbnails"
LOG_FILE = LOG_DIR / "inkpick.log"

DATA_DIR.mkdir(parents=True, exist_ok=True)
LOG_DIR.mkdir(parents=True, exist_ok=True)
THUMB_DIR.mkdir(parents=True, exist_ok=True)
