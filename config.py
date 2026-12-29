from __future__ import annotations

import os
from pathlib import Path

# 低资源运行：默认限制数值库/OpenMP 线程（人脸识别在 NAS 上很慢时也不要把机器吃满）。
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("NUMEXPR_NUM_THREADS", "1")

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
APP_VERSION = "1.10.2"

CITY_CSV = BASE_DIR / "data" / "world_cities_zh.csv"
DEFAULT_PROMPTS_FILE = BASE_DIR / "data" / "default_prompts.json"

LOG_DIR = DATA_DIR / "logs"
THUMB_DIR = DATA_DIR / "thumbnails"
FACE_THUMB_DIR = DATA_DIR / "faces"
FACE_MODEL_DIR = DATA_DIR / "models" / "insightface"
LOG_FILE = LOG_DIR / "inkpick.log"

# 仅用于自动化测试：启用确定性的假人脸引擎，避免下载模型/真实推理
FACE_MOCK = os.environ.get("INKPICK_FACE_MOCK", "0") == "1"

DATA_DIR.mkdir(parents=True, exist_ok=True)
LOG_DIR.mkdir(parents=True, exist_ok=True)
THUMB_DIR.mkdir(parents=True, exist_ok=True)
FACE_THUMB_DIR.mkdir(parents=True, exist_ok=True)
FACE_MODEL_DIR.mkdir(parents=True, exist_ok=True)
