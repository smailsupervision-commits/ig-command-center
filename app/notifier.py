"""Real-time notification bus (SSE) + Telegram, Discord, and Email SMTP dispatchers."""

from __future__ import annotations

import asyncio
import json
import smtplib
import urllib.error
import urllib.request
from email.message import EmailMessage
from typing import Any, Dict, List, Optional, Set

from app.db import Database

EVENT_PREF_MAP = {
    "follower_gain": "notify_on_follower_change",
    "follower_loss": "notify_on_follower_change",
    "comment": "notify_on_comment",
    "like_change": "notify_on_like_change",
    "mention": "notify_on_mention",
    "message": "notify_on_message",
    "diff_report": "notify_on_diff_upload",
}


class SSEBroker:
    """In-memory Server-Sent Events pub/sub broker for live browser updates."""

    def __init__(self) -> None:
        self._subscribers: Set[asyncio.Queue[Dict[str, Any]]] = set()

    def subscribe(self) -> asyncio.Queue[Dict[str, Any]]:
        q: asyncio.Queue[Dict[str, Any]] = asyncio.Queue(maxsize=100)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[Dict[str, Any]]) -> None:
        self._subscribers.discard(q)

    def publish(self, event: Dict[str, Any]) -> None:
        dead: List[asyncio.Queue[Dict[str, Any]]] = []
        for q in self._subscribers:
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                dead.append(q)
        for q in dead:
            self._subscribers.discard(q)


class Notifier:
    """Dispatches events to browser SSE + configured external alert channels."""

    def __init__(self, db: Database, broker: SSEBroker) -> None:
        self.db = db
        self.broker = broker

    def _should_notify(self, event_type: str, settings: Dict[str, str]) -> bool:
        pref_key = EVENT_PREF_MAP.get(event_type)
        if not pref_key:
            return True
        return settings.get(pref_key, "true").lower() == "true"

    async def emit(
        self,
        event_type: str,
        title: str,
        body: str = "",
        *,
        severity: str = "info",
        username: str = "",
        media_id: str = "",
        payload: Optional[Dict[str, Any]] = None,
        source: str = "poller",
        mode: Optional[str] = None,
        send_external: bool = True,
    ) -> Dict[str, Any]:
        active_mode = mode or self.db.current_mode()
        event = self.db.add_event(
            event_type=event_type,
            title=title,
            body=body,
            severity=severity,
            username=username,
            media_id=media_id,
            payload=payload,
            source=source,
            mode=active_mode,
        )
        self.broker.publish({"kind": "event", "data": event})

        if send_external:
            settings = self.db.get_settings(masked=False)
            if self._should_notify(event_type, settings):
                await asyncio.to_thread(self._dispatch_external_sync, event, settings)
        return event

    def _dispatch_external_sync(self, event: Dict[str, Any], settings: Dict[str, str]) -> List[Dict[str, str]]:
        results: List[Dict[str, str]] = []
        tg_token = settings.get("telegram_bot_token", "").strip()
        tg_chat = settings.get("telegram_chat_id", "").strip()
        if tg_token and tg_chat:
            ok, detail = send_telegram(tg_token, tg_chat, event["title"], event["body"])
            self.db.add_notification_log(event.get("id"), "telegram", "sent" if ok else "failed", detail)
            results.append({"channel": "telegram", "status": "sent" if ok else "failed", "detail": detail})

        discord_url = settings.get("discord_webhook_url", "").strip()
        if discord_url:
            ok, detail = send_discord(discord_url, event["title"], event["body"], event.get("severity", "info"))
            self.db.add_notification_log(event.get("id"), "discord", "sent" if ok else "failed", detail)
            results.append({"channel": "discord", "status": "sent" if ok else "failed", "detail": detail})

        smtp_host = settings.get("smtp_host", "").strip()
        smtp_to = settings.get("smtp_to", "").strip()
        if smtp_host and smtp_to:
            ok, detail = send_email(settings, event["title"], event["body"])
            self.db.add_notification_log(event.get("id"), "email", "sent" if ok else "failed", detail)
            results.append({"channel": "email", "status": "sent" if ok else "failed", "detail": detail})

        return results

    async def send_test(self, channel: str) -> Dict[str, Any]:
        settings = self.db.get_settings(masked=False)
        title = "IG Command Center — Test Alert"
        body = "Notifications are configured and working cleanly."
        if channel == "telegram":
            ok, detail = await asyncio.to_thread(
                send_telegram,
                settings.get("telegram_bot_token", "").strip(),
                settings.get("telegram_chat_id", "").strip(),
                title,
                body,
            )
        elif channel == "discord":
            ok, detail = await asyncio.to_thread(
                send_discord,
                settings.get("discord_webhook_url", "").strip(),
                title,
                body,
                "success",
            )
        elif channel == "email":
            ok, detail = await asyncio.to_thread(send_email, settings, title, body)
        else:
            return {"ok": False, "channel": channel, "detail": "Unknown channel."}
        self.db.add_notification_log(None, channel, "sent" if ok else "failed", detail)
        return {"ok": ok, "channel": channel, "detail": detail}


def send_telegram(bot_token: str, chat_id: str, title: str, body: str) -> tuple[bool, str]:
    if not bot_token or not chat_id:
        return False, "Missing Telegram bot token or chat ID."
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    text = f"*{title}*\n{body}" if body else f"*{title}*"
    payload = json.dumps({"chat_id": chat_id, "text": text, "parse_mode": "Markdown"}).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            return 200 <= resp.status < 300, f"HTTP {resp.status}"
    except urllib.error.HTTPError as exc:
        return False, f"HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')[:200]}"
    except Exception as exc:
        return False, str(exc)


def send_discord(webhook_url: str, title: str, body: str, severity: str = "info") -> tuple[bool, str]:
    if not webhook_url:
        return False, "Missing Discord webhook URL."
    color_map = {"success": 0x16794F, "warning": 0xB83227, "info": 0xC8374B}
    payload = json.dumps(
        {
            "username": "IG Command Center",
            "embeds": [
                {
                    "title": title[:256],
                    "description": body[:2000],
                    "color": color_map.get(severity, 0xC8374B),
                }
            ],
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        webhook_url,
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": "IGCommandCenter/1.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            return 200 <= resp.status < 300, f"HTTP {resp.status}"
    except urllib.error.HTTPError as exc:
        return False, f"HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')[:200]}"
    except Exception as exc:
        return False, str(exc)


def send_email(settings: Dict[str, str], title: str, body: str) -> tuple[bool, str]:
    host = settings.get("smtp_host", "").strip()
    port = int(settings.get("smtp_port", "587") or 587)
    user = settings.get("smtp_user", "").strip()
    password = settings.get("smtp_password", "").strip()
    mail_from = settings.get("smtp_from", "").strip() or user
    mail_to = settings.get("smtp_to", "").strip()
    use_tls = settings.get("smtp_use_tls", "true").lower() == "true"

    if not host or not mail_to or not mail_from:
        return False, "Missing SMTP host, sender, or recipient."

    msg = EmailMessage()
    msg["Subject"] = title
    msg["From"] = mail_from
    msg["To"] = mail_to
    msg.set_content(body or title)

    try:
        with smtplib.SMTP(host, port, timeout=15) as server:
            if use_tls:
                server.starttls()
            if user and password:
                server.login(user, password)
            server.send_message(msg)
        return True, f"Sent to {mail_to}"
    except Exception as exc:
        return False, str(exc)
