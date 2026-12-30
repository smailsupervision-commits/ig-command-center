"""Configuration loading, paths, and secret masking helpers."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Dict

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
STATIC_DIR = BASE_DIR / "static"
DB_PATH = Path(os.environ.get("IG_DB_PATH", str(DATA_DIR / "command_center.db")))

SECRET_KEYS = {
    "ig_access_token",
    "meta_app_secret",
    "webhook_verify_token",
    "telegram_bot_token",
    "discord_webhook_url",
    "smtp_password",
    "dashboard_pin",
}

DEFAULT_SETTINGS: Dict[str, str] = {
    "app_mode": "demo",
    "supervise_mode": "own",
    "target_username": "",
    "dashboard_pin": "",
    "ig_auth_mode": "instagram_login",
    "ig_graph_version": "v26.0",
    "ig_user_id": "",
    "ig_username": "",
    "ig_access_token": "",
    "meta_app_id": "",
    "meta_app_secret": "",
    "webhook_verify_token": "",
    "poll_interval_seconds": "600",
    "notify_on_follower_change": "true",
    "notify_on_comment": "true",
    "notify_on_like_change": "true",
    "notify_on_mention": "true",
    "notify_on_message": "true",
    "notify_on_diff_upload": "true",
    "telegram_bot_token": "",
    "telegram_chat_id": "",
    "discord_webhook_url": "",
    "smtp_host": "",
    "smtp_port": "587",
    "smtp_user": "",
    "smtp_password": "",
    "smtp_from": "",
    "smtp_to": "",
    "smtp_use_tls": "true",
}

ENV_KEY_MAP = {k.upper(): k for k in DEFAULT_SETTINGS}


def load_dotenv(env_path: Path | None = None) -> None:
    """Load key=value pairs from .env without overriding real environment variables."""
    target = env_path or (BASE_DIR / ".env")
    if not target.is_file():
        return
    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if (value.startswith('"') and value.endswith('"')) or (
            value.startswith("'") and value.endswith("'")
        ):
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


def env_defaults() -> Dict[str, str]:
    """Return effective defaults merged with environment variables."""
    merged = dict(DEFAULT_SETTINGS)
    for env_key, setting_key in ENV_KEY_MAP.items():
        if env_key in os.environ and os.environ[env_key] != "":
            merged[setting_key] = os.environ[env_key]
    return merged


def mask_secret(value: str) -> str:
    """Mask sensitive tokens before sending to the browser UI."""
    if not value:
        return ""
    if len(value) <= 8:
        return "•" * len(value)
    return f"{value[:4]}••••{value[-4:]}"


def is_masked_placeholder(value: str) -> bool:
    """Detect whether a submitted value is still a masked placeholder."""
    return "••••" in value or (len(value) > 0 and set(value) == {"•"})
