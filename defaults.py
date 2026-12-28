from __future__ import annotations

import json

import config


def _load_prompts() -> dict:
    try:
        raw = json.loads(config.DEFAULT_PROMPTS_FILE.read_text(encoding="utf-8"))
    except Exception:
        raw = {}
    return {
        "scoring_system": raw.get("call_vlm.system_prompt", ""),
        "scoring_user": raw.get("call_vlm.user_text", ""),
        "side_system": raw.get("generate_side_caption.system_prompt", ""),
        "side_user": raw.get("generate_side_caption.user_prompt", ""),
    }


DEFAULT_SETTINGS: dict = {
    "analysis": {
        "concurrency": 1,
        "batch_limit": 0,  # 0 = 不限制
        "timeout_sec": 600,
        "failover_cooldown_sec": 300,
        "vlm_max_long_edge": 2560,
        "jpeg_quality": 92,
        "temperature_main": 0.2,
        "temperature_side": 0.7,
        "side_caption_enabled": True,
        "side_caption_max_tokens": 64,
        "retry_failed": True,
        "max_attempts": 3,
    },
    "scoring": {
        "travel_bonus": 5.0,
        "home_lat": 22.543096,
        "home_lon": 114.057865,
        "home_radius_km": 60.0,
        "city_max_distance_km": 100.0,
        "city_grid_deg": 1.0,
    },
    "scan": {
        "extensions": [".jpg", ".jpeg", ".png", ".bmp", ".webp", ".heic", ".heif"],
        "skip_screenshots": True,
        "recursive": True,
        "exclude_patterns": ["screenshot"],
        "cleanup_deleted": True,
    },
    "schedule": {
        "incremental_enabled": False,
        "incremental_interval_minutes": 60,
        "daily_full_enabled": False,
        "daily_full_time": "03:00",
        "last_incremental_at": None,
        "last_daily_full_date": None,
    },
    "face": {
        "enabled": False,
        "require_before_analysis": False,
        "model_pack": "buffalo_l",
        "download_accelerator_url": "https://hf-mirror.com",
        "download_proxy": "",
        "match_threshold": 0.42,
        "cluster_threshold": 0.38,
        "auto_cluster": True,
        "small_group_size": 3,
        "det_size": 640,
        "det_score_threshold": 0.5,
        "min_face_size_px": 32,
        "max_faces_per_photo": 20,
        "image_max_edge": 2560,
        "threads": 2,
        "idle_unload_seconds": 300,
        "max_attempts": 2,
        "resource_guard_enabled": True,
        "guard_resume_seconds": 30,
        "cpu_threshold_percent": 80.0,
        "memory_threshold_percent": 85.0,
        "min_free_memory_mb": 256,
    },
    "prompts": _load_prompts(),
    "photo_frame": {
        "enabled": False,
        "memory_threshold": 70.0,
        "candidate_count": 5,
        "days_ahead": 30,
        "webdav_url": "https://dav.jianguoyun.com/dav/",
        "webdav_username": "",
        "webdav_password": "",
        "webdav_directory": "/InkPick",
        "viewing_distance_cm": 50,
        "dither_dbs": True,
        "ai_crop_check": False,
        "font_path": "",
    },
    "backup": {
        "enabled": False,
        "interval_days": 10,
        "webdav_directory": "/InkPick/backup",
        "last_backup_at": None,
        "last_backup_attempt_at": None,
        "last_backup_status": "never",
        "last_backup_error": "",
        "last_backup_size": 0,
    },
    "general": {
        "app_title": "InkPick · 墨选",
        "gallery_show_captions": True,
    },
}

# 可被控制台修改的键（last_* 是调度器内部状态）
SCHEDULE_USER_KEYS = [
    "incremental_enabled",
    "incremental_interval_minutes",
    "daily_full_enabled",
    "daily_full_time",
]

SECTION_KEYS = {key: list(value.keys()) for key, value in DEFAULT_SETTINGS.items()}
SECTION_KEYS["schedule"] = SCHEDULE_USER_KEYS
SECTION_KEYS["backup"] = ["enabled", "interval_days", "webdav_directory"]

# 数值边界（键: (min, max)）
NUMERIC_BOUNDS = {
    "concurrency": (1, 32),
    "batch_limit": (0, 10_000_000),
    "timeout_sec": (5, 3600),
    "failover_cooldown_sec": (0, 86400),
    "vlm_max_long_edge": (0, 20000),
    "jpeg_quality": (50, 100),
    "temperature_main": (0.0, 2.0),
    "temperature_side": (0.0, 2.0),
    "side_caption_max_tokens": (1, 4096),
    "max_attempts": (1, 20),
    "travel_bonus": (0.0, 50.0),
    "home_lat": (-90.0, 90.0),
    "home_lon": (-180.0, 180.0),
    "home_radius_km": (0.0, 20000.0),
    "city_max_distance_km": (1.0, 5000.0),
    "city_grid_deg": (0.05, 30.0),
    "incremental_interval_minutes": (1, 60 * 24 * 30),
    # 人脸识别
    "match_threshold": (0.1, 0.95),
    "cluster_threshold": (0.1, 0.95),
    "small_group_size": (1, 100),
    "det_size": (320, 1280),
    "det_score_threshold": (0.1, 0.95),
    "min_face_size_px": (8, 512),
    "max_faces_per_photo": (1, 100),
    "image_max_edge": (0, 20000),
    "threads": (1, 16),
    "idle_unload_seconds": (0, 86400),
    "guard_resume_seconds": (1, 3600),
    "cpu_threshold_percent": (1.0, 100.0),
    "memory_threshold_percent": (1.0, 100.0),
    "min_free_memory_mb": (0, 1_000_000),
    # 电子相框
    "memory_threshold": (0.0, 100.0),
    "candidate_count": (1, 20),
    "days_ahead": (1, 60),
    "viewing_distance_cm": (20, 500),
    "interval_days": (1, 365),
}

# 人脸模型包（首次启用时会下载到 /data/models/insightface，需联网）
FACE_MODEL_PACKS = [
    {
        "key": "buffalo_sc",
        "label": "buffalo_sc · 极轻量",
        "note": "加速源只下载识别必需的检测+识别模型（约 16MB）；官方完整 zip 约 14MB。精度最低，适合极低配 NAS 或先试用",
    },
    {
        "key": "buffalo_s",
        "label": "buffalo_s · 轻量",
        "note": "加速源只下载识别必需的检测+识别模型（约 16MB）；官方完整 zip 约 122MB。速度较快，跨年龄识别相对弱一些",
    },
    {
        "key": "buffalo_l",
        "label": "buffalo_l · 均衡（推荐）",
        "note": "加速源只下载识别必需的检测+识别模型（约 191MB）；官方完整 zip 约 275MB。SCRFD + ResNet50，速度与精度均衡；适合大多数家庭相册",
    },
    {
        "key": "antelopev2",
        "label": "antelopev2 · 高精度",
        "note": "加速源只下载识别必需的检测+识别模型（约 278MB）；官方完整 zip 约 344MB。SCRFD + ResNet100，更慢、更占内存；宝宝跨年龄变化大时可尝试",
    },
]
VALID_FACE_MODEL_PACKS = {p["key"] for p in FACE_MODEL_PACKS}

# 内置服务商：只提供默认 API 地址和一个默认模型，用户可在控制台修改；
# 不再内置大量模型列表，避免模型升级/下线导致配置过时。
PROVIDERS = [
    {
        "key": "deepseek",
        "provider": "DeepSeek",
        "base_url": "https://api.deepseek.com/chat/completions",
        "default_model": "deepseek-flash",
        "homepage": "https://platform.deepseek.com/",
        "note": "默认 deepseek-flash（支持图像理解）；已自动关闭思考模式",
    },
    {
        "key": "dashscope",
        "provider": "阿里云百炼 · DashScope",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        "default_model": "qwen3-vl-plus",
        "homepage": "https://bailian.console.aliyun.com/",
        "note": "通义千问视觉模型；自动关闭思考模式",
    },
    {
        "key": "zhipu",
        "provider": "智谱 AI · BigModel",
        "base_url": "https://open.bigmodel.cn/api/paas/v4/chat/completions",
        "default_model": "glm-4.5v",
        "homepage": "https://bigmodel.cn/",
        "note": "默认 GLM-4.5V；GLM-5.3/5.4 等强制思考模型无法关闭思考",
    },
    {
        "key": "openai",
        "provider": "OpenAI",
        "base_url": "https://api.openai.com/v1/chat/completions",
        "default_model": "gpt-4o",
        "homepage": "https://platform.openai.com/",
        "note": "默认非思考视觉模型；使用推理模型时会自动尝试关闭思考",
    },
    {
        "key": "moonshot",
        "provider": "月之暗面 · Moonshot",
        "base_url": "https://api.moonshot.cn/v1/chat/completions",
        "default_model": "moonshot-v1-8k-vision-preview",
        "homepage": "https://platform.moonshot.cn/",
        "note": "Kimi 视觉模型（默认模型非思考，可修改）",
    },
    {
        "key": "siliconflow",
        "provider": "硅基流动 · SiliconFlow",
        "base_url": "https://api.siliconflow.cn/v1/chat/completions",
        "default_model": "Qwen/Qwen2.5-VL-72B-Instruct",
        "homepage": "https://siliconflow.cn/",
        "note": "默认非思考视觉模型；自动附带关闭思考参数",
    },
    {
        "key": "openrouter",
        "provider": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1/chat/completions",
        "default_model": "qwen/qwen2.5-vl-72b-instruct",
        "homepage": "https://openrouter.ai/",
        "note": "默认非思考视觉模型；自动附带 reasoning.effort=none",
    },
    {
        "key": "lmstudio",
        "provider": "本地 · LM Studio",
        "base_url": "http://host.docker.internal:1234/v1/chat/completions",
        "default_model": "qwen2.5-vl-7b-instruct",
        "homepage": "https://lmstudio.ai/",
        "note": "本地视觉模型；默认使用非思考模型（模型名可改）",
    },
    {
        "key": "ollama",
        "provider": "本地 · Ollama",
        "base_url": "http://host.docker.internal:11434/v1/chat/completions",
        "default_model": "qwen2.5vl:7b",
        "homepage": "https://ollama.com/",
        "note": "本地视觉模型；默认使用非思考模型（模型名可改）",
    },
]

_THINKING_OFF_BY_URL = [
    ("siliconflow", {"enable_thinking": False}),
    ("dashscope", {"enable_thinking": False}),
    ("aliyuncs.com", {"enable_thinking": False}),
    ("bigmodel.cn", {"thinking": {"type": "disabled"}}),
    ("api.deepseek.com", {"thinking": {"type": "disabled"}}),
    ("openrouter.ai", {"reasoning": {"effort": "none"}}),
]


def _is_openai_reasoning_model(model: str) -> bool:
    m = (model or "").strip().lower()
    return m.startswith(("o1", "o3", "o4", "gpt-5", "gpt-6"))


def thinking_off_body(provider: str, base_url: str, model_name: str) -> dict:
    """Return provider-specific request fields that disable model thinking/reasoning.

    InkPick does not use thinking mode. Built-in providers get their documented
    "thinking disabled" parameter automatically; unknown/custom providers can
    supply extra request body fields via the channel's ``extra_body`` JSON.
    """
    prov = (provider or "").strip().lower()
    url = (base_url or "").strip().lower()
    model = (model_name or "").strip().lower()
    for needle, fields in _THINKING_OFF_BY_URL:
        if needle in url:
            return dict(fields)
    if "api.openai.com" in url or "openai.azure.com" in url:
        return {"reasoning_effort": "none"} if _is_openai_reasoning_model(model) else {}
    if "deepseek" in prov:
        return {"thinking": {"type": "disabled"}}
    if "智谱" in prov or "zhipu" in prov or "bigmodel" in prov:
        return {"thinking": {"type": "disabled"}}
    if "百炼" in prov or "dashscope" in prov or "通义" in prov:
        return {"enable_thinking": False}
    if "硅基流动" in prov or "siliconflow" in prov:
        return {"enable_thinking": False}
    if "openrouter" in prov:
        return {"reasoning": {"effort": "none"}}
    if "openai" in prov:
        return {"reasoning_effort": "none"} if _is_openai_reasoning_model(model) else {}
    return {}
