from __future__ import annotations

import os

from nicegui import ui

from video_recreation.config import (
    AUTH_COOKIE_SECURE,
    AUTH_PASSWORD,
    AUTH_SESSION_MAX_AGE,
    AUTH_SESSION_SECRET,
)
from video_recreation.ui import configure_static_files


if not AUTH_PASSWORD:
    raise RuntimeError("请在 .env 中设置 APP_PASSWORD 后再启动工作台。")
if len(AUTH_SESSION_SECRET) < 32:
    raise RuntimeError("APP_SESSION_SECRET 至少需要 32 个字符，请先在 .env 中生成。")

configure_static_files()

ui.run(
    host=os.getenv("VIDEO_RECREATION_HOST", "127.0.0.1"),
    port=int(os.getenv("VIDEO_RECREATION_PORT", "8080")),
    title="CUTSCENE · 爆款视频复刻工作台",
    favicon="🎬",
    dark=True,
    reload=False,
    show=False,
    storage_secret=AUTH_SESSION_SECRET,
    session_middleware_kwargs={
        "max_age": AUTH_SESSION_MAX_AGE,
        "same_site": "lax",
        "https_only": AUTH_COOKIE_SECURE,
    },
)
