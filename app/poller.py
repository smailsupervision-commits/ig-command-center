"""Background polling engine for official Instagram Graph API deltas."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict

from app.db import Database, utc_now_iso
from app.instagram_api import InstagramAPIError, InstagramClient, extract_rate_limit_pct
from app.notifier import Notifier


class AccountPoller:
    """Periodically polls Meta's official API while respecting rate limits."""

    def __init__(self, db: Database, notifier: Notifier) -> None:
        self.db = db
        self.notifier = notifier
        self._task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()
        self.is_syncing = False
        self.last_rate_limit_pct = 0
        self.last_rate_limit_detail = ""
        self.last_error = ""

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self) -> None:
        while not self._stop_event.is_set():
            settings = self.db.get_settings(masked=False)
            interval = max(120, int(settings.get("poll_interval_seconds", "600") or 600))
            if settings.get("app_mode") == "live" and settings.get("ig_access_token"):
                try:
                    await self.sync_live_account()
                except Exception as exc:
                    self.last_error = str(exc)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=interval)
            except asyncio.TimeoutError:
                continue

    async def sync_live_account(self) -> Dict[str, Any]:
        """Run a full rate-limit-aware sync against the official Instagram Platform API."""
        if self.is_syncing:
            return {"ok": False, "detail": "Sync already in progress."}
        self.is_syncing = True
        started = time.monotonic()
        settings = self.db.get_settings(masked=False)
        token = settings.get("ig_access_token", "").strip()
        if not token:
            self.is_syncing = False
            raise InstagramAPIError("No Instagram access token configured. Add it in Settings first.")

        client = InstagramClient(
            access_token=token,
            ig_user_id=settings.get("ig_user_id", "").strip(),
            auth_mode=settings.get("ig_auth_mode", "instagram_login"),
            graph_version=settings.get("ig_graph_version", "v26.0"),
        )

        new_events = 0
        supervise_mode = settings.get("supervise_mode", "own").strip().lower()
        target_username = settings.get("target_username", "").strip().lstrip("@").lower()
        try:
            if supervise_mode == "username_discovery" and target_username:
                return await self._sync_business_discovery(client, target_username, started)

            prev_account = self.db.get_account("live")
            profile = await asyncio.to_thread(client.get_profile)
            profile["last_synced_at"] = utc_now_iso()
            self.db.upsert_account(profile, "live")

            # Keep username / user ID handy in settings if discovered
            updates = {}
            if profile.get("ig_user_id") and not settings.get("ig_user_id"):
                updates["ig_user_id"] = profile["ig_user_id"]
            if profile.get("username"):
                updates["ig_username"] = profile["username"]
            if updates:
                self.db.update_settings(updates)

            # Detect follower count delta (only if same account)
            if prev_account and prev_account.get("username", "").lower() == profile.get("username", "").lower():
                diff = int(profile["followers_count"]) - int(prev_account["followers_count"])
                if diff > 0:
                    await self.notifier.emit(
                        event_type="follower_gain",
                        severity="success",
                        title=f"+{diff} new follower{'s' if diff != 1 else ''}",
                        body=f"Total followers rose from {prev_account['followers_count']:,} → {profile['followers_count']:,}.",
                        source="poller",
                        mode="live",
                    )
                    new_events += 1
                elif diff < 0:
                    lost = abs(diff)
                    await self.notifier.emit(
                        event_type="follower_loss",
                        severity="warning",
                        title=f"-{lost} follower{'s' if lost != 1 else ''} lost",
                        body=f"Total followers dropped from {prev_account['followers_count']:,} → {profile['followers_count']:,}. Upload a Meta export to identify exact usernames.",
                        source="poller",
                        mode="live",
                    )
                    new_events += 1

            # Daily Insights snapshot
            now_dt = datetime.now(timezone.utc)
            since = int((now_dt - timedelta(days=1)).timestamp())
            until = int(now_dt.timestamp())
            acct_insights = await asyncio.to_thread(client.get_account_insights, since, until)
            self.db.upsert_insights_daily(
                [
                    {
                        "day": now_dt.strftime("%Y-%m-%d"),
                        "followers_count": profile["followers_count"],
                        **acct_insights,
                    }
                ],
                "live",
            )

            # Demographics (100+ followers)
            if profile["followers_count"] >= 100:
                demos = await asyncio.to_thread(client.get_audience_demographics)
                for dim, items in demos.items():
                    if items:
                        self.db.replace_demographics(dim, items, "live")

            # Recent media + insights + comment diffs
            media_list = await asyncio.to_thread(client.get_media, 20)
            for idx, m in enumerate(media_list):
                if idx < 12:
                    ins = await asyncio.to_thread(client.get_media_insights, m["ig_media_id"])
                    m.update(
                        {
                            "reach": ins.get("reach", 0),
                            "views": ins.get("views", 0),
                            "saved": ins.get("saved", 0),
                            "shares": ins.get("shares", 0),
                            "total_interactions": ins.get("total_interactions", 0),
                        }
                    )
                prev_m = self.db.upsert_media(m, "live")
                if prev_m:
                    like_delta = int(m["like_count"]) - int(prev_m["like_count"])
                    if like_delta > 0:
                        snippet = (m["caption"][:60] + "…") if len(m["caption"]) > 60 else m["caption"]
                        await self.notifier.emit(
                            event_type="like_change",
                            severity="info",
                            title=f"+{like_delta} new like{'s' if like_delta != 1 else ''} on post",
                            body=f"Likes: {prev_m['like_count']:,} → {m['like_count']:,} · {snippet or m['ig_media_id']}",
                            media_id=m["ig_media_id"],
                            source="poller",
                            mode="live",
                        )
                        new_events += 1

                # Poll comments on latest 8 posts to keep API usage lean
                if idx < 8:
                    try:
                        comments = await asyncio.to_thread(client.get_comments, m["ig_media_id"], 30)
                        for c in comments:
                            is_new = self.db.upsert_comment(c, "live")
                            if is_new and prev_m is not None:
                                await self.notifier.emit(
                                    event_type="comment",
                                    severity="info",
                                    title=f"New comment from @{c['username']}",
                                    body=c["text"],
                                    username=c["username"],
                                    media_id=m["ig_media_id"],
                                    source="poller",
                                    mode="live",
                                )
                                new_events += 1
                    except InstagramAPIError:
                        continue

            elapsed_ms = int((time.monotonic() - started) * 1000)
            pct, detail = extract_rate_limit_pct(client.last_usage_header)
            self.last_rate_limit_pct = pct
            self.last_rate_limit_detail = detail
            self.last_error = ""
            self.db.add_poll_log(
                "ok",
                f"Synced @{profile['username']}, {len(media_list)} media items, {new_events} new alert(s)",
                client.requests_used,
                elapsed_ms,
                "",
            )
            return {
                "ok": True,
                "username": profile["username"],
                "followers_count": profile["followers_count"],
                "media_synced": len(media_list),
                "new_events": new_events,
                "requests_used": client.requests_used,
                "duration_ms": elapsed_ms,
                "rate_limit_pct": pct,
            }
        except InstagramAPIError as exc:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            self.last_error = str(exc)
            self.db.add_poll_log("error", "Sync failed", client.requests_used, elapsed_ms, str(exc))
            raise
        finally:
            self.is_syncing = False

    async def _sync_business_discovery(
        self,
        client: InstagramClient,
        target_username: str,
        started: float,
    ) -> Dict[str, Any]:
        """Supervise any public Business/Creator @username with no login to the target account."""
        new_events = 0
        prev_account = self.db.get_account("live")
        same_target = bool(prev_account and prev_account.get("username", "").lower() == target_username.lower())

        bundle = await asyncio.to_thread(client.get_business_discovery, target_username, 20)
        profile = bundle["profile"]
        media_list = bundle["media"]
        profile["last_synced_at"] = utc_now_iso()
        self.db.upsert_account(profile, "live")

        gained_today = 0
        lost_today = 0
        if same_target and prev_account:
            delta = int(profile["followers_count"]) - int(prev_account["followers_count"])
            if delta > 0:
                gained_today = delta
                await self.notifier.emit(
                    event_type="follower_gain",
                    severity="success",
                    title=f"@{profile['username']}: +{delta} new follower{'s' if delta != 1 else ''}",
                    body=f"Total followers rose from {prev_account['followers_count']:,} → {profile['followers_count']:,} (Business Discovery).",
                    source="discovery",
                    mode="live",
                )
                new_events += 1
            elif delta < 0:
                lost_today = abs(delta)
                await self.notifier.emit(
                    event_type="follower_loss",
                    severity="warning",
                    title=f"@{profile['username']}: -{lost_today} follower{'s' if lost_today != 1 else ''}",
                    body=f"Total followers dropped from {prev_account['followers_count']:,} → {profile['followers_count']:,} (Business Discovery).",
                    source="discovery",
                    mode="live",
                )
                new_events += 1

        today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        existing_days = {r["day"]: r for r in self.db.get_insights_daily("live", days=2)}
        prev_day = existing_days.get(today_str) if same_target else None
        self.db.upsert_insights_daily(
            [
                {
                    "day": today_str,
                    "followers_count": profile["followers_count"],
                    "followers_gained": (prev_day["followers_gained"] if prev_day else 0) + gained_today,
                    "followers_lost": (prev_day["followers_lost"] if prev_day else 0) + lost_today,
                    "reach": 0,
                    "views": sum(int(m.get("views", 0) or 0) for m in media_list),
                    "profile_views": 0,
                    "website_clicks": 0,
                    "accounts_engaged": sum(int(m.get("total_interactions", 0) or 0) for m in media_list),
                }
            ],
            "live",
        )

        for m in media_list:
            prev_m = self.db.upsert_media(m, "live")
            snippet = (m["caption"][:60] + "…") if len(m["caption"]) > 60 else m["caption"]
            if prev_m is None and same_target:
                await self.notifier.emit(
                    event_type="publish",
                    severity="info",
                    title=f"@{profile['username']} posted a new {m['media_product_type'].lower()}",
                    body=snippet or m["permalink"] or m["ig_media_id"],
                    username=profile["username"],
                    media_id=m["ig_media_id"],
                    source="discovery",
                    mode="live",
                )
                new_events += 1
            elif prev_m is not None and same_target:
                if not m.get("likes_hidden"):
                    like_delta = int(m["like_count"]) - int(prev_m["like_count"])
                    if like_delta > 0:
                        await self.notifier.emit(
                            event_type="like_change",
                            severity="info",
                            title=f"+{like_delta} new like{'s' if like_delta != 1 else ''} on @{profile['username']}",
                            body=f"Likes: {prev_m['like_count']:,} → {m['like_count']:,} · {snippet or m['ig_media_id']}",
                            username=profile["username"],
                            media_id=m["ig_media_id"],
                            source="discovery",
                            mode="live",
                        )
                        new_events += 1
                cmt_delta = int(m["comments_count"]) - int(prev_m["comments_count"])
                if cmt_delta > 0:
                    await self.notifier.emit(
                        event_type="comment",
                        severity="info",
                        title=f"+{cmt_delta} new comment{'s' if cmt_delta != 1 else ''} on @{profile['username']}",
                        body=f"Comments count: {prev_m['comments_count']:,} → {m['comments_count']:,} (comment text requires target account login).",
                        username=profile["username"],
                        media_id=m["ig_media_id"],
                        source="discovery",
                        mode="live",
                    )
                    new_events += 1

        elapsed_ms = int((time.monotonic() - started) * 1000)
        pct, detail = extract_rate_limit_pct(client.last_usage_header)
        self.last_rate_limit_pct = pct
        self.last_rate_limit_detail = detail
        self.last_error = ""
        self.db.add_poll_log(
            "ok",
            f"Discovery synced @{profile['username']} (no target login), {len(media_list)} media, {new_events} alert(s)",
            client.requests_used,
            elapsed_ms,
            "",
        )
        return {
            "ok": True,
            "supervise_mode": "username_discovery",
            "username": profile["username"],
            "followers_count": profile["followers_count"],
            "media_synced": len(media_list),
            "new_events": new_events,
            "requests_used": client.requests_used,
            "duration_ms": elapsed_ms,
            "rate_limit_pct": pct,
        }
