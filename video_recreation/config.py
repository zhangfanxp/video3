from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any

from dotenv import load_dotenv, set_key, unset_key


PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = PROJECT_ROOT / ".env"
USERS_PATH = PROJECT_ROOT / "users.json"
load_dotenv(ENV_PATH, override=False)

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

_SETTINGS_ENV = "APP_USER_SETTINGS_JSON"
_DEFAULT_ADMIN = {"username": "admin", "password": "1qaz2wsx", "is_admin": True}
_config_lock = threading.RLock()
_USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")


def ensure_user_store() -> None:
    """Create the local plaintext account file on first run."""
    if USERS_PATH.exists():
        return
    _write_users([_DEFAULT_ADMIN])


def _write_users(users: list[dict[str, Any]]) -> None:
    USERS_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = USERS_PATH.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps({"users": users}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.chmod(temporary, 0o600)
    temporary.replace(USERS_PATH)


def load_users() -> list[dict[str, Any]]:
    ensure_user_store()
    try:
        content = json.loads(USERS_PATH.read_text(encoding="utf-8"))
        users = content["users"]
        if not isinstance(users, list):
            raise ValueError("users 必须是列表")
        valid_users = [
            user
            for user in users
            if isinstance(user, dict)
            and isinstance(user.get("username"), str)
            and isinstance(user.get("password"), str)
        ]
        return valid_users
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        raise RuntimeError(f"无法读取账号文件 {USERS_PATH}：{exc}") from exc


def authenticate_user(username: str, password: str) -> dict[str, Any] | None:
    import hmac

    username_bytes = username.encode("utf-8")
    password_bytes = password.encode("utf-8")
    for user in load_users():
        username_matches = hmac.compare_digest(
            username_bytes, user["username"].encode("utf-8")
        )
        password_matches = hmac.compare_digest(
            password_bytes, user["password"].encode("utf-8")
        )
        if username_matches and password_matches:
            return dict(user)
    return None


def get_user(username: str) -> dict[str, Any] | None:
    return next((user for user in load_users() if user["username"] == username), None)


def create_user(username: str, password: str) -> None:
    username = username.strip()
    if not _USERNAME_PATTERN.fullmatch(username):
        raise ValueError("账号只能包含英文字母、数字、点、短横线和下划线，长度为 1–32 位。")
    if len(password) < 8:
        raise ValueError("密码至少需要 8 个字符。")
    with _config_lock:
        users = load_users()
        if any(user["username"].casefold() == username.casefold() for user in users):
            raise ValueError("该账号已存在。")
        users.append({"username": username, "password": password, "is_admin": False})
        _write_users(users)


def update_user_password(username: str, password: str) -> None:
    if len(password) < 8:
        raise ValueError("密码至少需要 8 个字符。")
    with _config_lock:
        users = load_users()
        user = next((item for item in users if item["username"] == username), None)
        if not user:
            raise ValueError("账号不存在。")
        user["password"] = password
        _write_users(users)


def delete_user(username: str) -> None:
    if username == "admin":
        raise ValueError("默认管理员账号不能删除。")
    with _config_lock:
        users = load_users()
        remaining = [user for user in users if user["username"] != username]
        if len(remaining) == len(users):
            raise ValueError("账号不存在。")
        _write_users(remaining)
        settings = _load_user_settings()
        settings.pop(username, None)
        _write_user_settings(settings)


def _load_user_settings() -> dict[str, dict[str, Any]]:
    raw = os.getenv(_SETTINGS_ENV, "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f".env 中的 {_SETTINGS_ENV} 不是有效 JSON：{exc}") from exc
    if not isinstance(parsed, dict):
        raise RuntimeError(f".env 中的 {_SETTINGS_ENV} 必须是 JSON 对象。")
    return {
        username: settings
        for username, settings in parsed.items()
        if isinstance(username, str) and isinstance(settings, dict)
    }


def _write_user_settings(settings: dict[str, dict[str, Any]]) -> None:
    compact = json.dumps(settings, ensure_ascii=False, separators=(",", ":"))
    ENV_PATH.touch(exist_ok=True)
    set_key(str(ENV_PATH), _SETTINGS_ENV, compact, quote_mode="always")
    os.environ[_SETTINGS_ENV] = compact


def migrate_legacy_settings() -> None:
    """Move old single-user .env values into admin's private settings record."""
    with _config_lock:
        if os.getenv(_SETTINGS_ENV, "").strip():
            return
        old_values = {
            key: os.getenv(ENV_BINDINGS[key], str(default))
            for key, default in DEFAULTS.items()
        }
        _write_user_settings({"admin": old_values})
        for env_name in [*ENV_BINDINGS.values(), "APP_USERNAME", "APP_PASSWORD"]:
            unset_key(str(ENV_PATH), env_name)
            os.environ.pop(env_name, None)


def load_settings(username: str | None = None) -> dict[str, Any]:
    username = username or "admin"
    settings = dict(DEFAULTS)
    settings.update(_load_user_settings().get(username, {}))
    return settings


def save_settings(username: str, values: dict[str, Any]) -> dict[str, Any]:
    with _config_lock:
        all_settings = _load_user_settings()
        user_settings = dict(DEFAULTS)
        user_settings.update(all_settings.get(username, {}))
        for key, value in values.items():
            if key in ENV_BINDINGS:
                user_settings[key] = str(value)
        all_settings[username] = user_settings
        _write_user_settings(all_settings)
    return load_settings(username)


def project_dir(project_id: str) -> Path:
    path = DATA_ROOT / "projects" / project_id
    path.mkdir(parents=True, exist_ok=True)
    return path
