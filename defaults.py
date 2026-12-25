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
    "prompts": _load_prompts(),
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
}

PROVIDERS = [
    {
        "provider": "阿里云百炼 · DashScope",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        "homepage": "https://bailian.console.aliyun.com/",
        "models": [
            {"model": "qwen3-vl-plus", "label": "Qwen3-VL-Plus", "note": "通义千问3 视觉模型，能力均衡，推荐"},
            {"model": "qwen3-vl-flash", "label": "Qwen3-VL-Flash", "note": "轻量快速、成本更低"},
            {"model": "qwen-vl-max", "label": "Qwen-VL-Max", "note": "经典视觉旗舰模型"},
            {"model": "qwen-vl-plus", "label": "Qwen-VL-Plus", "note": "经典视觉性价比模型"},
        ],
    },
    {
        "provider": "智谱 AI · BigModel",
        "base_url": "https://open.bigmodel.cn/api/paas/v4/chat/completions",
        "homepage": "https://bigmodel.cn/",
        "models": [
            {"model": "glm-4.5v", "label": "GLM-4.5V", "note": "智谱多模态视觉推理模型"},
            {"model": "glm-4v-plus", "label": "GLM-4V-Plus", "note": "智谱视觉旗舰"},
            {"model": "glm-4v-flash", "label": "GLM-4V-Flash", "note": "智谱免费/低成本视觉模型"},
        ],
    },
    {
        "provider": "OpenAI",
        "base_url": "https://api.openai.com/v1/chat/completions",
        "homepage": "https://platform.openai.com/",
        "models": [
            {"model": "gpt-4o", "label": "GPT-4o", "note": "多模态旗舰"},
            {"model": "gpt-4o-mini", "label": "GPT-4o-mini", "note": "多模态性价比"},
            {"model": "gpt-4.1", "label": "GPT-4.1", "note": "OpenAI 新一代旗舰"},
            {"model": "gpt-4.1-mini", "label": "GPT-4.1-mini", "note": "OpenAI 新一代轻量"},
        ],
    },
    {
        "provider": "月之暗面 · Moonshot",
        "base_url": "https://api.moonshot.cn/v1/chat/completions",
        "homepage": "https://platform.moonshot.cn/",
        "models": [
            {"model": "moonshot-v1-8k-vision-preview", "label": "Kimi Vision 8K", "note": "Kimi 视觉预览模型"},
            {"model": "moonshot-v1-32k-vision-preview", "label": "Kimi Vision 32K", "note": "Kimi 视觉预览模型（长上下文）"},
        ],
    },
    {
        "provider": "硅基流动 · SiliconFlow",
        "base_url": "https://api.siliconflow.cn/v1/chat/completions",
        "homepage": "https://siliconflow.cn/",
        "models": [
            {"model": "Qwen/Qwen2.5-VL-72B-Instruct", "label": "Qwen2.5-VL-72B", "note": "开源视觉大模型，效果好"},
            {"model": "Qwen/Qwen2.5-VL-32B-Instruct", "label": "Qwen2.5-VL-32B", "note": "开源视觉大模型，均衡"},
            {"model": "Qwen/Qwen2.5-VL-7B-Instruct", "label": "Qwen2.5-VL-7B", "note": "轻量视觉模型"},
        ],
    },
    {
        "provider": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1/chat/completions",
        "homepage": "https://openrouter.ai/",
        "models": [
            {"model": "google/gemini-2.5-flash", "label": "Gemini 2.5 Flash", "note": "多模态，速度快"},
            {"model": "qwen/qwen2.5-vl-72b-instruct", "label": "Qwen2.5-VL-72B", "note": "开源视觉模型"},
        ],
    },
    {
        "provider": "本地 · LM Studio",
        "base_url": "http://host.docker.internal:1234/v1/chat/completions",
        "homepage": "https://lmstudio.ai/",
        "models": [
            {"model": "qwen3-vl-32b-instruct", "label": "Qwen3-VL-32B (LM Studio)", "note": "原项目作者使用的本地模型"},
        ],
    },
    {
        "provider": "本地 · Ollama",
        "base_url": "http://host.docker.internal:11434/v1/chat/completions",
        "homepage": "https://ollama.com/",
        "models": [
            {"model": "qwen3-vl:32b", "label": "Qwen3-VL 32B (Ollama)", "note": "本地视觉模型"},
            {"model": "qwen2.5vl:7b", "label": "Qwen2.5-VL 7B (Ollama)", "note": "本地轻量视觉模型"},
            {"model": "llama3.2-vision:11b", "label": "Llama 3.2 Vision 11B", "note": "本地视觉模型"},
        ],
    },
]
