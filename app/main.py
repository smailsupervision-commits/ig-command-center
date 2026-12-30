"""IG Command Center — FastAPI server, webhooks, SSE stream, and REST API."""

from __future__ import annotations

import asyncio
import csv
import hashlib
import hmac
import io
import json
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.config import (
    DEFAULT_SETTINGS,
    SECRET_KEYS,
    STATIC_DIR,
    is_masked_placeholder,
    load_dotenv,
)
from app.db import Database, utc_now_iso
from app.demo_data import seed_demo_data
from app.diff_engine import (
    compute_snapshot_diff,
    parse_json_handles,
    parse_meta_zip,
    parse_text_handles,
)
from app.instagram_api import (
    InstagramAPIError,
    InstagramClient,
    parse_webhook_payload,
    verify_webhook_signature,
)
from app.notifier import Notifier, SSEBroker
from app.poller import AccountPoller

load_dotenv()

COOKIE_NAME = "ig_cc_session"


def _make_session_token(pin: str) -> str:
    return hmac.new(pin.encode("utf-8"), b"ig-command-center-v1", hashlib.sha256).hexdigest()


class SettingsUpdatePayload(BaseModel):
    updates: Dict[str, Any] = Field(default_factory=dict)


class ReplyPayload(BaseModel):
    message: str = Field(min_length=1, max_length=2200)


class HidePayload(BaseModel):
    hide: bool


class PublishPayload(BaseModel):
    media_type: str = "IMAGE"
    image_url: str = ""
    video_url: str = ""
    caption: str = ""


class SimulateEventPayload(BaseModel):
    event_type: str = "comment"


class TestNotificationPayload(BaseModel):
    channel: str


class PinPayload(BaseModel):
    pin: str


class MarkReadPayload(BaseModel):
    event_id: Optional[int] = None


class SnapshotComparePayload(BaseModel):
    prev_snapshot_id: int
    curr_snapshot_id: int


def create_app(db_path: str | None = None) -> FastAPI:
    db = Database(db_path)
    seed_demo_data(db)
    broker = SSEBroker()
    notifier = Notifier(db, broker)
    poller = AccountPoller(db, notifier)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        poller.start()
        yield
        await poller.stop()

    app = FastAPI(title="IG Command Center", version="1.0.0", lifespan=lifespan)
    app.state.db = db
    app.state.broker = broker
    app.state.notifier = notifier
    app.state.poller = poller

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    # ------------------------------------------------------------------
    # Optional PIN Auth Guard
    # ------------------------------------------------------------------
    def require_auth(request: Request) -> None:
        pin = db.get_setting("dashboard_pin", "").strip()
        if not pin:
            return
        cookie = request.cookies.get(COOKIE_NAME, "")
        expected = _make_session_token(pin)
        if not hmac.compare_digest(cookie, expected):
            raise HTTPException(status_code=401, detail="Dashboard is locked. Enter your PIN.")

    # ------------------------------------------------------------------
    # UI Root & Auth
    # ------------------------------------------------------------------
    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(str(STATIC_DIR / "index.html"))

    @app.get("/api/health")
    async def health() -> Dict[str, Any]:
        pin_enabled = bool(db.get_setting("dashboard_pin", "").strip())
        return {
            "ok": True,
            "mode": db.current_mode(),
            "pin_enabled": pin_enabled,
            "syncing": poller.is_syncing,
        }

    @app.post("/api/auth/login")
    async def auth_login(body: PinPayload, response: Response) -> Dict[str, Any]:
        pin = db.get_setting("dashboard_pin", "").strip()
        if not pin or hmac.compare_digest(body.pin.strip(), pin):
            token = _make_session_token(pin) if pin else ""
            if token:
                response.set_cookie(
                    COOKIE_NAME,
                    token,
                    httponly=True,
                    samesite="lax",
                    max_age=60 * 60 * 24 * 14,
                )
            return {"ok": True}
        raise HTTPException(status_code=403, detail="Incorrect PIN.")

    @app.post("/api/auth/logout")
    async def auth_logout(response: Response) -> Dict[str, Any]:
        response.delete_cookie(COOKIE_NAME)
        return {"ok": True}

    @app.get("/api/auth/status")
    async def auth_status(request: Request) -> Dict[str, Any]:
        pin = db.get_setting("dashboard_pin", "").strip()
        if not pin:
            return {"locked": False, "pin_enabled": False}
        cookie = request.cookies.get(COOKIE_NAME, "")
        unlocked = bool(cookie) and hmac.compare_digest(cookie, _make_session_token(pin))
        return {"locked": not unlocked, "pin_enabled": True}

    # ------------------------------------------------------------------
    # Overview / Dashboard Data
    # ------------------------------------------------------------------
    @app.get("/api/overview", dependencies=[Depends(require_auth)])
    async def overview(days: int = Query(30, ge=7, le=90)) -> Dict[str, Any]:
        mode = db.current_mode()
        account = db.get_account(mode)
        insights = db.get_insights_daily(mode, days=days)
        demographics = db.get_demographics(mode)
        media = db.list_media(mode, limit=12)
        recent_events = db.list_events(mode, limit=12)
        latest_diff = db.get_latest_diff(mode)
        unread = db.unread_event_count(mode)
        last_poll = db.get_last_poll_log()

        total_gained = sum(d["followers_gained"] for d in insights)
        total_lost = sum(d["followers_lost"] for d in insights)
        total_reach = sum(d["reach"] for d in insights)
        total_views = sum(d["views"] for d in insights)
        total_engaged = sum(d["accounts_engaged"] for d in insights)
        engagement_rate = round((total_engaged / total_reach) * 100, 2) if total_reach > 0 else 0.0

        # Best performing post by total interactions
        top_post = max(media, key=lambda m: m.get("total_interactions", 0), default=None)

        return {
            "mode": mode,
            "supervise_mode": db.get_setting("supervise_mode", "own"),
            "target_username": db.get_setting("target_username", ""),
            "account": account,
            "kpis": {
                "followers_count": account["followers_count"] if account else 0,
                "follows_count": account["follows_count"] if account else 0,
                "media_count": account["media_count"] if account else 0,
                "period_days": days,
                "followers_gained": total_gained,
                "followers_lost": total_lost,
                "net_followers": total_gained - total_lost,
                "reach": total_reach,
                "views": total_views,
                "accounts_engaged": total_engaged,
                "engagement_rate": engagement_rate,
                "unread_events": unread,
            },
            "insights": insights,
            "demographics": demographics,
            "top_post": top_post,
            "recent_events": recent_events,
            "latest_diff": latest_diff,
            "last_poll": last_poll,
            "rate_limit_pct": poller.last_rate_limit_pct,
            "rate_limit_detail": poller.last_rate_limit_detail,
            "last_error": poller.last_error,
            "syncing": poller.is_syncing,
        }

    # ------------------------------------------------------------------
    # Events & Live SSE Stream
    # ------------------------------------------------------------------
    @app.get("/api/events", dependencies=[Depends(require_auth)])
    async def list_events(
        event_type: str = "",
        unread_only: bool = False,
        limit: int = Query(100, ge=1, le=500),
    ) -> Dict[str, Any]:
        mode = db.current_mode()
        return {
            "mode": mode,
            "unread_count": db.unread_event_count(mode),
            "events": db.list_events(mode, event_type=event_type, unread_only=unread_only, limit=limit),
        }

    @app.post("/api/events/read", dependencies=[Depends(require_auth)])
    async def mark_read(body: MarkReadPayload) -> Dict[str, Any]:
        mode = db.current_mode()
        updated = db.mark_events_read(mode, body.event_id)
        return {"ok": True, "updated": updated, "unread_count": db.unread_event_count(mode)}

    @app.post("/api/events/simulate", dependencies=[Depends(require_auth)])
    async def simulate_event(body: SimulateEventPayload) -> Dict[str, Any]:
        if db.current_mode() != "demo":
            raise HTTPException(status_code=400, detail="Event simulation is only available in Demo mode.")
        samples = {
            "comment": ("comment", "info", "New comment from @kavya.visuals", "This composition feels like a postcard from another decade. What time did you shoot?", "kavya.visuals", "demo_post_1"),
            "follower_gain": ("follower_gain", "success", "+12 new followers recorded", "Official Insights total moved up by 12 followers since the last check.", "", ""),
            "follower_loss": ("follower_loss", "warning", "2 unfollows detected", "Total count decreased by 2 in official Insights. Upload a Meta export to compare exact handles.", "", ""),
            "like_change": ("like_change", "info", "+19 new likes on Fort Kochi Reel", "Likes increased from 2,915 → 2,934 since the previous poll.", "", "demo_post_3"),
            "mention": ("mention", "info", "Your account was @mentioned", "Mentioned in a story roundup by @india.unfolded.", "india.unfolded", "demo_post_4"),
            "message": ("message", "info", "New DM from @neha.prints", "Love the Varanasi dawn shot! Do you ship archival prints to Pune?", "neha.prints", ""),
        }
        et, sev, title, text, user, mid = samples.get(body.event_type, samples["comment"])
        event = await notifier.emit(
            event_type=et,
            severity=sev,
            title=title,
            body=text,
            username=user,
            media_id=mid,
            source="simulator",
            mode="demo",
            send_external=False,
        )
        return {"ok": True, "event": event}

    @app.get("/api/events/stream", dependencies=[Depends(require_auth)])
    async def event_stream(request: Request) -> StreamingResponse:
        queue = broker.subscribe()

        async def generator():
            try:
                yield "event: connected\ndata: {\"ok\": true}\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        msg = await asyncio.wait_for(queue.get(), timeout=20.0)
                        yield f"event: {msg.get('kind', 'message')}\ndata: {json.dumps(msg.get('data', {}))}\n\n"
                    except asyncio.TimeoutError:
                        yield ": heartbeat\n\n"
            finally:
                broker.unsubscribe(queue)

        return StreamingResponse(
            generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    # ------------------------------------------------------------------
    # Media & Post Insights
    # ------------------------------------------------------------------
    @app.get("/api/media", dependencies=[Depends(require_auth)])
    async def get_media_list(limit: int = Query(50, ge=1, le=200)) -> Dict[str, Any]:
        mode = db.current_mode()
        return {"mode": mode, "items": db.list_media(mode, limit=limit)}

    @app.get("/api/media/{ig_media_id}", dependencies=[Depends(require_auth)])
    async def get_media_detail(ig_media_id: str) -> Dict[str, Any]:
        mode = db.current_mode()
        item = db.get_media(ig_media_id, mode)
        if not item:
            raise HTTPException(status_code=404, detail="Media item not found.")
        comments = db.list_comments(mode, ig_media_id=ig_media_id, limit=200)
        return {"item": item, "comments": comments}

    # ------------------------------------------------------------------
    # Comments Moderation
    # ------------------------------------------------------------------
    @app.get("/api/comments", dependencies=[Depends(require_auth)])
    async def get_comments(
        media_id: str = "",
        search: str = "",
        limit: int = Query(100, ge=1, le=300),
    ) -> Dict[str, Any]:
        mode = db.current_mode()
        return {
            "mode": mode,
            "comments": db.list_comments(mode, ig_media_id=media_id or None, search=search, limit=limit),
        }

    def _build_live_client() -> InstagramClient:
        settings = db.get_settings(masked=False)
        token = settings.get("ig_access_token", "").strip()
        if not token:
            raise HTTPException(status_code=400, detail="Instagram access token is missing.")
        return InstagramClient(
            access_token=token,
            ig_user_id=settings.get("ig_user_id", "").strip(),
            auth_mode=settings.get("ig_auth_mode", "instagram_login"),
            graph_version=settings.get("ig_graph_version", "v26.0"),
        )

    @app.post("/api/comments/{ig_comment_id}/reply", dependencies=[Depends(require_auth)])
    async def reply_comment(ig_comment_id: str, body: ReplyPayload) -> Dict[str, Any]:
        mode = db.current_mode()
        existing = db.get_comment(ig_comment_id, mode)
        if not existing:
            raise HTTPException(status_code=404, detail="Comment not found.")
        if mode == "live":
            client = _build_live_client()
            try:
                await asyncio.to_thread(client.reply_to_comment, ig_comment_id, body.message.strip())
            except InstagramAPIError as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc
        db.update_comment_state(ig_comment_id, mode, reply_text=body.message.strip())
        return {"ok": True, "comment": db.get_comment(ig_comment_id, mode), "mode": mode}

    @app.post("/api/comments/{ig_comment_id}/hide", dependencies=[Depends(require_auth)])
    async def hide_comment(ig_comment_id: str, body: HidePayload) -> Dict[str, Any]:
        mode = db.current_mode()
        existing = db.get_comment(ig_comment_id, mode)
        if not existing:
            raise HTTPException(status_code=404, detail="Comment not found.")
        if mode == "live":
            client = _build_live_client()
            try:
                await asyncio.to_thread(client.set_comment_hidden, ig_comment_id, body.hide)
            except InstagramAPIError as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc
        db.update_comment_state(ig_comment_id, mode, is_hidden=body.hide)
        return {"ok": True, "comment": db.get_comment(ig_comment_id, mode), "mode": mode}

    @app.delete("/api/comments/{ig_comment_id}", dependencies=[Depends(require_auth)])
    async def delete_comment(ig_comment_id: str) -> Dict[str, Any]:
        mode = db.current_mode()
        existing = db.get_comment(ig_comment_id, mode)
        if not existing:
            raise HTTPException(status_code=404, detail="Comment not found.")
        if mode == "live":
            client = _build_live_client()
            try:
                await asyncio.to_thread(client.delete_comment, ig_comment_id)
            except InstagramAPIError as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc
        db.delete_comment_local(ig_comment_id, mode)
        return {"ok": True, "mode": mode}

    # ------------------------------------------------------------------
    # Content Publishing (Official 2-step container flow)
    # ------------------------------------------------------------------
    @app.post("/api/publish", dependencies=[Depends(require_auth)])
    async def publish_post(body: PublishPayload) -> Dict[str, Any]:
        mode = db.current_mode()
        media_type = body.media_type.upper()
        if media_type == "IMAGE" and not body.image_url.strip():
            raise HTTPException(status_code=400, detail="A public HTTPS image URL is required to publish a photo.")
        if media_type == "REELS" and not body.video_url.strip():
            raise HTTPException(status_code=400, detail="A public HTTPS video URL is required to publish a Reel.")

        if mode == "demo":
            event = await notifier.emit(
                event_type="publish",
                severity="success",
                title=f"Demo {media_type.lower()} publish previewed",
                body=body.caption[:140] or "No caption",
                source="studio",
                mode="demo",
                send_external=False,
            )
            return {
                "ok": True,
                "mode": "demo",
                "detail": "Demo mode active — connect your Meta API token in Settings to publish live to Instagram.",
                "event": event,
            }

        client = _build_live_client()
        try:
            result = await asyncio.to_thread(
                client.publish_media,
                image_url=body.image_url.strip(),
                video_url=body.video_url.strip(),
                caption=body.caption.strip(),
                media_type=media_type,
            )
            await notifier.emit(
                event_type="publish",
                severity="success",
                title=f"Published new {media_type.lower()} to Instagram",
                body=body.caption[:140] or f"Published ID: {result.get('published_id')}",
                media_id=str(result.get("published_id") or ""),
                source="studio",
                mode="live",
            )
            return {"ok": True, "mode": "live", **result}
        except InstagramAPIError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    # ------------------------------------------------------------------
    # Follower Snapshots & Exact Username Diff Engine
    # ------------------------------------------------------------------
    @app.get("/api/snapshots", dependencies=[Depends(require_auth)])
    async def list_snapshots() -> Dict[str, Any]:
        mode = db.current_mode()
        return {
            "mode": mode,
            "snapshots": db.list_follower_snapshots(mode, include_lists=False),
            "diffs": db.list_diffs(mode, limit=20),
            "latest_diff": db.get_latest_diff(mode),
        }

    @app.post("/api/snapshots/upload", dependencies=[Depends(require_auth)])
    async def upload_snapshot(
        source_label: str = Form("Uploaded Meta Export"),
        notes: str = Form(""),
        export_zip: Optional[UploadFile] = File(None),
        followers_file: Optional[UploadFile] = File(None),
        following_file: Optional[UploadFile] = File(None),
        followers_text: str = Form(""),
        following_text: str = Form(""),
    ) -> Dict[str, Any]:
        mode = db.current_mode()
        followers: List[str] = []
        following: List[str] = []
        matched_files: List[str] = []
        snap_type = "meta_export"

        if export_zip and export_zip.filename:
            raw = await export_zip.read()
            try:
                f1, f2, matched = parse_meta_zip(raw)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"Could not read ZIP file: {exc}") from exc
            followers.extend(f1)
            following.extend(f2)
            matched_files.extend(matched)

        if followers_file and followers_file.filename:
            raw_text = (await followers_file.read()).decode("utf-8", errors="replace")
            if followers_file.filename.lower().endswith(".json"):
                try:
                    f1, f2 = parse_json_handles(json.loads(raw_text))
                    followers.extend(f1 or f2)
                except json.JSONDecodeError as exc:
                    raise HTTPException(status_code=400, detail=f"Invalid followers JSON: {exc}") from exc
            else:
                snap_type = "manual_list"
                followers.extend(parse_text_handles(raw_text))
            matched_files.append(followers_file.filename)

        if following_file and following_file.filename:
            raw_text = (await following_file.read()).decode("utf-8", errors="replace")
            if following_file.filename.lower().endswith(".json"):
                try:
                    f1, f2 = parse_json_handles(json.loads(raw_text))
                    following.extend(f2 or f1)
                except json.JSONDecodeError as exc:
                    raise HTTPException(status_code=400, detail=f"Invalid following JSON: {exc}") from exc
            else:
                snap_type = "manual_list"
                following.extend(parse_text_handles(raw_text))
            matched_files.append(following_file.filename)

        if followers_text.strip():
            snap_type = "manual_list"
            followers.extend(parse_text_handles(followers_text))
        if following_text.strip():
            snap_type = "manual_list"
            following.extend(parse_text_handles(following_text))

        followers = sorted(set(followers))
        following = sorted(set(following))

        if not followers and not following:
            raise HTTPException(
                status_code=400,
                detail="No usernames found. Upload a Meta Accounts Center .zip export, followers_1.json / following.json, or paste usernames.",
            )

        existing = db.list_follower_snapshots(mode, include_lists=True)
        prev = existing[0] if existing else None

        snap = db.add_follower_snapshot(
            source_label=source_label.strip() or "Meta Export Snapshot",
            followers=followers,
            following=following,
            snapshot_type=snap_type,
            notes=notes.strip(),
            mode=mode,
        )

        diff = compute_snapshot_diff(
            curr_followers=snap["followers"],
            curr_following=snap["following"],
            prev_followers=prev["followers"] if prev else None,
            prev_following=prev["following"] if prev else None,
            prev_snapshot_id=prev["id"] if prev else None,
            curr_snapshot_id=snap["id"],
        )
        saved_diff = db.save_follower_diff(diff, mode)

        summary = (
            f"Followers: {snap['follower_count']:,} · Following: {snap['following_count']:,}"
        )
        if prev:
            summary += f" · +{len(diff['gained'])} gained / -{len(diff['lost'])} lost"
        await notifier.emit(
            event_type="diff_report",
            severity="success",
            title=f"Snapshot saved: {snap['source_label']}",
            body=summary,
            source="export_diff",
            mode=mode,
            payload={
                "gained_count": len(diff["gained"]),
                "lost_count": len(diff["lost"]),
                "not_following_back_count": len(diff["not_following_back"]),
            },
        )

        return {
            "ok": True,
            "snapshot": {k: v for k, v in snap.items() if k not in ("followers", "following")},
            "diff": saved_diff,
            "matched_files": matched_files,
        }

    @app.post("/api/snapshots/compare", dependencies=[Depends(require_auth)])
    async def compare_snapshots(body: SnapshotComparePayload) -> Dict[str, Any]:
        mode = db.current_mode()
        prev = db.get_follower_snapshot(body.prev_snapshot_id, mode)
        curr = db.get_follower_snapshot(body.curr_snapshot_id, mode)
        if not prev or not curr:
            raise HTTPException(status_code=404, detail="One or both snapshots not found.")
        diff = compute_snapshot_diff(
            curr_followers=curr["followers"],
            curr_following=curr["following"],
            prev_followers=prev["followers"],
            prev_following=prev["following"],
            prev_snapshot_id=prev["id"],
            curr_snapshot_id=curr["id"],
        )
        return {"ok": True, "diff": diff}

    # ------------------------------------------------------------------
    # Manual Sync & Settings
    # ------------------------------------------------------------------
    @app.post("/api/sync", dependencies=[Depends(require_auth)])
    async def manual_sync() -> Dict[str, Any]:
        if db.current_mode() == "demo":
            return {
                "ok": True,
                "mode": "demo",
                "detail": "Demo mode active. Switch to Live mode with your Meta API token in Settings to sync your real account.",
            }
        try:
            result = await poller.sync_live_account()
            return result
        except InstagramAPIError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.get("/api/settings", dependencies=[Depends(require_auth)])
    async def get_settings() -> Dict[str, Any]:
        masked = db.get_settings(masked=True)
        raw = db.get_settings(masked=False)
        secret_status = {k: bool(raw.get(k, "").strip()) for k in SECRET_KEYS}
        return {
            "settings": masked,
            "secret_status": secret_status,
            "notification_logs": db.list_notification_logs(limit=25),
            "last_poll": db.get_last_poll_log(),
            "rate_limit_pct": poller.last_rate_limit_pct,
        }

    @app.put("/api/settings", dependencies=[Depends(require_auth)])
    async def update_settings(body: SettingsUpdatePayload) -> Dict[str, Any]:
        clean: Dict[str, str] = {}
        for key, val in body.updates.items():
            if key not in DEFAULT_SETTINGS:
                continue
            sval = str(val)
            # Never overwrite an existing secret with a masked UI placeholder
            if key in SECRET_KEYS and is_masked_placeholder(sval):
                continue
            if key == "app_mode":
                sval = "live" if sval.lower() == "live" else "demo"
            if key == "supervise_mode":
                sval = "username_discovery" if sval.lower() == "username_discovery" else "own"
            if key == "target_username":
                sval = sval.strip().lstrip("@").lower()
            if key == "poll_interval_seconds":
                try:
                    sval = str(max(120, int(sval)))
                except ValueError:
                    sval = "600"
            clean[key] = sval
        db.update_settings(clean)
        masked = db.get_settings(masked=True)
        raw = db.get_settings(masked=False)
        return {
            "ok": True,
            "settings": masked,
            "secret_status": {k: bool(raw.get(k, "").strip()) for k in SECRET_KEYS},
        }

    @app.post("/api/settings/test-notification", dependencies=[Depends(require_auth)])
    async def test_notification(body: TestNotificationPayload) -> Dict[str, Any]:
        return await notifier.send_test(body.channel.strip().lower())

    # ------------------------------------------------------------------
    # Exports (JSON / CSV)
    # ------------------------------------------------------------------
    @app.get("/api/export/{kind}", dependencies=[Depends(require_auth)])
    async def export_data(kind: str, fmt: str = Query("json", pattern="^(json|csv)$")) -> Response:
        mode = db.current_mode()
        if kind == "events":
            rows = db.list_events(mode, limit=500)
        elif kind == "media":
            rows = db.list_media(mode, limit=200)
        elif kind == "comments":
            rows = db.list_comments(mode, limit=500)
        elif kind == "insights":
            rows = db.get_insights_daily(mode, days=90)
        elif kind == "diff":
            diff = db.get_latest_diff(mode)
            if not diff:
                raise HTTPException(status_code=404, detail="No follower diff available yet.")
            rows = [diff]
        else:
            raise HTTPException(status_code=404, detail="Unknown export dataset.")

        filename = f"ig-{kind}-{mode}.{fmt}"
        if fmt == "json":
            return Response(
                content=json.dumps(rows, indent=2, ensure_ascii=False),
                media_type="application/json",
                headers={"Content-Disposition": f'attachment; filename="{filename}"'},
            )

        output = io.StringIO()
        if kind == "diff" and rows:
            writer = csv.writer(output)
            writer.writerow(["category", "username"])
            d = rows[0]
            for cat in ("gained", "lost", "new_following", "unfollowed_by_me", "not_following_back", "fans"):
                for u in d.get(cat, []):
                    writer.writerow([cat, u])
        elif rows:
            keys = [k for k in rows[0].keys() if not isinstance(rows[0][k], (dict, list))]
            writer = csv.DictWriter(output, fieldnames=keys)
            writer.writeheader()
            for r in rows:
                writer.writerow({k: r.get(k, "") for k in keys})
        return Response(
            content=output.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    # ------------------------------------------------------------------
    # Official Meta Webhooks Endpoint
    # ------------------------------------------------------------------
    @app.get("/webhooks/instagram")
    async def verify_webhook(
        hub_mode: str = Query("", alias="hub.mode"),
        hub_verify_token: str = Query("", alias="hub.verify_token"),
        hub_challenge: str = Query("", alias="hub.challenge"),
    ) -> Response:
        expected = db.get_setting("webhook_verify_token", "").strip()
        if hub_mode == "subscribe" and expected and hmac.compare_digest(hub_verify_token, expected):
            return PlainTextResponse(content=hub_challenge, status_code=200)
        return PlainTextResponse(content="Verification failed", status_code=403)

    @app.post("/webhooks/instagram")
    async def receive_webhook(request: Request) -> JSONResponse:
        raw_body = await request.body()
        app_secret = db.get_setting("meta_app_secret", "").strip()
        signature = request.headers.get("X-Hub-Signature-256", "")

        if app_secret:
            if not verify_webhook_signature(raw_body, signature, app_secret):
                raise HTTPException(status_code=403, detail="Invalid X-Hub-Signature-256 signature.")

        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=400, detail=f"Invalid JSON payload: {exc}") from exc

        normalized = parse_webhook_payload(payload)
        stored = 0
        for ev in normalized:
            if ev["event_type"] == "comment" and ev.get("comment_id"):
                db.upsert_comment(
                    {
                        "ig_comment_id": ev["comment_id"],
                        "ig_media_id": ev.get("media_id", ""),
                        "parent_id": ev.get("parent_id"),
                        "username": ev.get("username") or "unknown",
                        "text": ev.get("body", ""),
                        "timestamp": utc_now_iso(),
                    },
                    "live",
                )
            await notifier.emit(
                event_type=ev["event_type"],
                severity=ev.get("severity", "info"),
                title=ev["title"],
                body=ev.get("body", ""),
                username=ev.get("username", ""),
                media_id=ev.get("media_id", ""),
                payload=ev.get("payload"),
                source="webhook",
                mode="live",
            )
            stored += 1

        return JSONResponse({"ok": True, "processed": stored})

    return app


app = create_app()
