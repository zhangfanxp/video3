from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv, set_key


PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = PROJECT_ROOT / ".env"
load_dotenv(ENV_PATH, override=False)

AUTH_USERNAME = os.getenv("APP_USERNAME", "admin")
AUTH_PASSWORD = os.getenv("APP_PASSWORD", "")
AUTH_SESSION_SECRET = os.getenv("APP_SESSION_SECRET", "")
AUTH_SESSION_MAX_AGE = int(os.getenv("APP_SESSION_MAX_AGE", "43200"))
AUTH_COOKIE_SECURE = os.getenv("APP_COOKIE_SECURE", "true").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}

_data_root = Path(
    os.getenv("VIDEO_RECREATION_DATA", str(PROJECT_ROOT / "data"))
).expanduser()
DATA_ROOT = (
    _data_root if _data_root.is_absolute() else PROJECT_ROOT / _data_root
).resolve()

ENV_BINDINGS = {
    "scene_api_url": "SCENE_API_URL",
    "asr_url": "VIBEVOICE_ASR_URL",
    "qwen_base_url": "QWEN_API_BASE_URL",
    "qwen_frame_model": "QWEN_FRAME_MODEL",
    "qwen_video_model": "QWEN_VIDEO_MODEL",
    "dashscope_api_key": "DASHSCOPE_API_KEY",
    "wan_base_url": "WAN_API_BASE_URL",
    "wan_model": "WAN_MODEL",
    "ffmpeg_path": "FFMPEG_PATH",
    "ffprobe_path": "FFPROBE_PATH",
}

DEFAULTS: dict[str, Any] = {
    "scene_api_url": "",
    "asr_url": "http://127.0.0.1:7862/api/asr",
    "qwen_base_url": "https://llm-0nr9mznstg4wrz4h.cn-beijing.maas.aliyuncs.com/compatible-mode/v1",
    "qwen_frame_model": "qwen3.7-flash",
    "qwen_video_model": "qwen3.8-flash",
    "dashscope_api_key": "",
    "wan_base_url": "https://llm-0nr9mznstg4wrz4h.cn-beijing.maas.aliyuncs.com/api/v1",
    "wan_model": "wan3.0-video",
    "ffmpeg_path": "ffmpeg",
    "ffprobe_path": "ffprobe",
}


def load_settings() -> dict[str, Any]:
    load_dotenv(ENV_PATH, override=False)
    return {
        key: os.getenv(ENV_BINDINGS[key], str(default))
        for key, default in DEFAULTS.items()
    }


def save_settings(values: dict[str, Any]) -> dict[str, Any]:
    ENV_PATH.touch(exist_ok=True)
    for key, value in values.items():
        env_name = ENV_BINDINGS.get(key)
        if not env_name:
            continue
        text = str(value)
        set_key(str(ENV_PATH), env_name, text, quote_mode="auto")
        os.environ[env_name] = text
    return load_settings()


def project_dir(project_id: str) -> Path:
    path = DATA_ROOT / "projects" / project_id
    path.mkdir(parents=True, exist_ok=True)
    return path
