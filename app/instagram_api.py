"""Official Instagram Platform API client (Graph API v26.0) & webhook utilities.

Supports both:
- Instagram API with Instagram Login (`graph.instagram.com`)
- Instagram API with Facebook Login (`graph.facebook.com`)

Uses Python stdlib `urllib` so zero extra HTTP libraries are required.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

_USERNAME_RE = re.compile(r"^[a-z0-9._]{1,30}$")


class InstagramAPIError(RuntimeError):
    """Raised when Meta Graph API returns an error or HTTP failure."""

    def __init__(self, message: str, status_code: int = 0, code: Optional[int] = None, raw: Any = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.raw = raw


class InstagramClient:
    """Thin client for Meta's Official Instagram Platform endpoints."""

    def __init__(
        self,
        access_token: str,
        ig_user_id: str,
        auth_mode: str = "instagram_login",
        graph_version: str = "v26.0",
        timeout: float = 20.0,
    ) -> None:
        self.access_token = access_token.strip()
        self.ig_user_id = ig_user_id.strip() or "me"
        self.auth_mode = auth_mode if auth_mode in ("instagram_login", "facebook_login") else "instagram_login"
        self.graph_version = graph_version.strip() or "v26.0"
        self.timeout = timeout
        self.requests_used = 0
        self.last_usage_header: Dict[str, Any] = {}

    @property
    def base_url(self) -> str:
        host = "graph.instagram.com" if self.auth_mode == "instagram_login" else "graph.facebook.com"
        return f"https://{host}/{self.graph_version}"

    def _request(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        data: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if not self.access_token:
            raise InstagramAPIError("Missing Instagram access token.", status_code=401)
        query = dict(params or {})
        query["access_token"] = self.access_token
        encoded_qs = urllib.parse.urlencode(query, doseq=True)
        clean_path = path.lstrip("/")
        url = f"{self.base_url}/{clean_path}?{encoded_qs}"

        body_bytes = None
        headers = {"Accept": "application/json", "User-Agent": "IGCommandCenter/1.0"}
        if data is not None:
            body_bytes = urllib.parse.urlencode(data).encode("utf-8")
            headers["Content-Type"] = "application/x-www-form-urlencoded"

        req = urllib.request.Request(url, data=body_bytes, headers=headers, method=method.upper())
        self.requests_used += 1
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                self._capture_usage(resp.headers)
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            self._capture_usage(exc.headers)
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw)
                err = parsed.get("error", {})
                msg = err.get("message") or raw or str(exc)
                code = err.get("code")
            except json.JSONDecodeError:
                parsed = raw
                msg = raw or str(exc)
                code = None
            raise InstagramAPIError(msg, status_code=exc.code, code=code, raw=parsed) from exc
        except urllib.error.URLError as exc:
            raise InstagramAPIError(f"Network error contacting Meta API: {exc.reason}") from exc

    def _capture_usage(self, headers: Any) -> None:
        if not headers:
            return
        for hdr in ("X-App-Usage", "X-Business-Use-Case-Usage"):
            val = headers.get(hdr)
            if val:
                try:
                    self.last_usage_header[hdr] = json.loads(val)
                except json.JSONDecodeError:
                    self.last_usage_header[hdr] = val

    # ------------------------------------------------------------------
    # Profile & Insights
    # ------------------------------------------------------------------
    def get_profile(self) -> Dict[str, Any]:
        fields = (
            "id,user_id,username,name,biography,website,account_type,"
            "profile_picture_url,followers_count,follows_count,media_count"
        )
        if self.auth_mode == "facebook_login":
            fields = (
                "id,username,name,biography,website,"
                "profile_picture_url,followers_count,follows_count,media_count"
            )
        target = self.ig_user_id if self.auth_mode == "facebook_login" else "me"
        data = self._request("GET", target, params={"fields": fields})
        return {
            "ig_user_id": str(data.get("user_id") or data.get("id") or self.ig_user_id),
            "username": data.get("username", ""),
            "name": data.get("name", ""),
            "biography": data.get("biography", ""),
            "website": data.get("website", ""),
            "account_type": data.get("account_type", "BUSINESS"),
            "profile_picture_url": data.get("profile_picture_url", ""),
            "followers_count": int(data.get("followers_count", 0) or 0),
            "follows_count": int(data.get("follows_count", 0) or 0),
            "media_count": int(data.get("media_count", 0) or 0),
        }

    def get_media(self, limit: int = 24) -> List[Dict[str, Any]]:
        fields = (
            "id,caption,media_type,media_product_type,media_url,thumbnail_url,"
            "permalink,timestamp,like_count,comments_count"
        )
        target = self.ig_user_id if self.auth_mode == "facebook_login" else "me"
        res = self._request("GET", f"{target}/media", params={"fields": fields, "limit": limit})
        items = []
        for row in res.get("data", []):
            items.append(
                {
                    "ig_media_id": str(row.get("id", "")),
                    "caption": row.get("caption", "") or "",
                    "media_type": row.get("media_type", "IMAGE"),
                    "media_product_type": row.get("media_product_type", "FEED"),
                    "media_url": row.get("media_url", "") or "",
                    "thumbnail_url": row.get("thumbnail_url", "") or row.get("media_url", "") or "",
                    "permalink": row.get("permalink", "") or "",
                    "timestamp": row.get("timestamp", "") or "",
                    "like_count": int(row.get("like_count", 0) or 0),
                    "comments_count": int(row.get("comments_count", 0) or 0),
                }
            )
        return items

    def get_media_insights(self, ig_media_id: str) -> Dict[str, int]:
        metrics = "reach,saved,shares,total_interactions,views"
        try:
            res = self._request("GET", f"{ig_media_id}/insights", params={"metric": metrics})
        except InstagramAPIError:
            # Older media types may not support all metrics; gracefully retry minimal set
            try:
                res = self._request("GET", f"{ig_media_id}/insights", params={"metric": "reach,saved,total_interactions"})
            except InstagramAPIError:
                return {}
        out: Dict[str, int] = {}
        for item in res.get("data", []):
            name = item.get("name")
            values = item.get("values") or []
            if name and values:
                val = values[0].get("value")
                if isinstance(val, (int, float)):
                    out[name] = int(val)
        return out

    def get_account_insights(self, since: int, until: int) -> Dict[str, Any]:
        target = self.ig_user_id if self.auth_mode == "facebook_login" else "me"
        summary: Dict[str, int] = {
            "reach": 0,
            "views": 0,
            "profile_views": 0,
            "website_clicks": 0,
            "accounts_engaged": 0,
            "followers_gained": 0,
            "followers_lost": 0,
        }
        try:
            res = self._request(
                "GET",
                f"{target}/insights",
                params={
                    "metric": "reach,profile_views,website_clicks,accounts_engaged,views",
                    "metric_type": "total_value",
                    "period": "day",
                    "since": since,
                    "until": until,
                },
            )
            for item in res.get("data", []):
                name = item.get("name")
                val = (item.get("total_value") or {}).get("value")
                if name in summary and isinstance(val, (int, float)):
                    summary[name] = int(val)
        except InstagramAPIError:
            pass

        try:
            fu = self._request(
                "GET",
                f"{target}/insights",
                params={
                    "metric": "follows_and_unfollows",
                    "metric_type": "total_value",
                    "breakdown": "follow_type",
                    "period": "day",
                    "since": since,
                    "until": until,
                },
            )
            for item in fu.get("data", []):
                breakdowns = (item.get("total_value") or {}).get("breakdowns") or []
                for bd in breakdowns:
                    for res_item in bd.get("results") or []:
                        dims = res_item.get("dimension_values") or []
                        val = int(res_item.get("value", 0) or 0)
                        if "FOLLOWER" in dims:
                            summary["followers_gained"] = val
                        elif "NON_FOLLOWER" in dims:
                            summary["followers_lost"] = val
        except InstagramAPIError:
            pass
        return summary

    def get_audience_demographics(self) -> Dict[str, List[Dict[str, Any]]]:
        target = self.ig_user_id if self.auth_mode == "facebook_login" else "me"
        out: Dict[str, List[Dict[str, Any]]] = {"city": [], "country": [], "age_gender": []}
        mapping = {"city": "city", "country": "country", "age,gender": "age_gender"}
        for breakdown, bucket in mapping.items():
            try:
                res = self._request(
                    "GET",
                    f"{target}/insights",
                    params={
                        "metric": "follower_demographics",
                        "period": "lifetime",
                        "timeframe": "this_month",
                        "metric_type": "total_value",
                        "breakdown": breakdown,
                    },
                )
                for item in res.get("data", []):
                    breakdowns = (item.get("total_value") or {}).get("breakdowns") or []
                    for bd in breakdowns:
                        for entry in bd.get("results") or []:
                            dims = entry.get("dimension_values") or []
                            label = " · ".join(str(d) for d in dims)
                            out[bucket].append({"label": label, "value": int(entry.get("value", 0) or 0)})
            except InstagramAPIError:
                continue
        return out

    # ------------------------------------------------------------------
    # Comments & Moderation
    # ------------------------------------------------------------------
    def get_comments(self, ig_media_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        fields = "id,username,text,timestamp,like_count,hidden,parent_id"
        res = self._request("GET", f"{ig_media_id}/comments", params={"fields": fields, "limit": limit})
        out = []
        for row in res.get("data", []):
            out.append(
                {
                    "ig_comment_id": str(row.get("id", "")),
                    "ig_media_id": ig_media_id,
                    "parent_id": row.get("parent_id"),
                    "username": row.get("username") or (row.get("from") or {}).get("username") or "unknown",
                    "text": row.get("text", "") or "",
                    "timestamp": row.get("timestamp", "") or "",
                    "like_count": int(row.get("like_count", 0) or 0),
                    "is_hidden": bool(row.get("hidden", False)),
                }
            )
        return out

    def reply_to_comment(self, ig_comment_id: str, message: str) -> Dict[str, Any]:
        return self._request("POST", f"{ig_comment_id}/replies", data={"message": message})

    def set_comment_hidden(self, ig_comment_id: str, hide: bool) -> Dict[str, Any]:
        return self._request("POST", ig_comment_id, data={"hide": "true" if hide else "false"})

    def delete_comment(self, ig_comment_id: str) -> Dict[str, Any]:
        return self._request("DELETE", ig_comment_id)

    # ------------------------------------------------------------------
    # Content Publishing (official 2-step container flow)
    # ------------------------------------------------------------------
    def publish_media(
        self,
        *,
        image_url: str = "",
        video_url: str = "",
        caption: str = "",
        media_type: str = "IMAGE",
    ) -> Dict[str, Any]:
        target = self.ig_user_id if self.auth_mode == "facebook_login" else "me"
        payload: Dict[str, str] = {"caption": caption}
        if media_type == "REELS" and video_url:
            payload["media_type"] = "REELS"
            payload["video_url"] = video_url
        elif image_url:
            payload["image_url"] = image_url
        else:
            raise InstagramAPIError("Provide a public image_url (for photo) or video_url (for Reel).")

        container = self._request("POST", f"{target}/media", data=payload)
        creation_id = container.get("id")
        if not creation_id:
            raise InstagramAPIError("Meta API did not return a media container ID.", raw=container)
        published = self._request("POST", f"{target}/media_publish", data={"creation_id": str(creation_id)})
        return {"container_id": creation_id, "published_id": published.get("id"), "raw": published}

    # ------------------------------------------------------------------
    # Business Discovery (Supervise any public Business/Creator by username)
    # ------------------------------------------------------------------
    def get_business_discovery(self, target_username: str, limit: int = 20) -> Dict[str, Any]:
        """Fetch public metadata and media for another Business/Creator account by username.

        Requires Facebook Login or Unified Login (`graph.facebook.com`) with your own
        account token (`instagram_basic`, `instagram_manage_insights`, `pages_read_engagement`).
        The supervised target account does NOT need to log in or grant OAuth consent.
        """
        handle = target_username.strip().lstrip("@").lower()
        if not _USERNAME_RE.match(handle):
            raise InstagramAPIError(
                f"Invalid Instagram username '{target_username}'. Use letters, numbers, dots, or underscores only.",
                status_code=400,
            )
        if self.auth_mode != "facebook_login":
            raise InstagramAPIError(
                "Business Discovery (username-only supervision) requires Meta Facebook Login or Unified Login "
                "(graph.facebook.com). Switch 'Meta Login Flow' to Facebook Login in Settings.",
                status_code=400,
            )
        if not self.ig_user_id or self.ig_user_id == "me":
            raise InstagramAPIError(
                "Your own Instagram User ID (linked to a Facebook Page) is required to call Business Discovery.",
                status_code=400,
            )

        safe_limit = max(1, min(50, int(limit)))
        fields = (
            f"business_discovery.username({handle})"
            "{id,username,name,biography,website,profile_picture_url,"
            "followers_count,follows_count,media_count,"
            f"media.limit({safe_limit})"
            "{id,caption,media_type,media_product_type,media_url,thumbnail_url,"
            "permalink,timestamp,like_count,comments_count,view_count}}"
        )
        res = self._request("GET", self.ig_user_id, params={"fields": fields})
        bd = res.get("business_discovery")
        if not isinstance(bd, dict):
            raise InstagramAPIError(
                f"Meta did not return data for @{handle}. It must be a public Business or Creator account (not personal/private/age-gated).",
                status_code=404,
                raw=res,
            )

        profile = {
            "ig_user_id": str(bd.get("id") or f"bd_{handle}"),
            "username": bd.get("username", handle),
            "name": bd.get("name", "") or bd.get("username", handle),
            "biography": bd.get("biography", "") or "",
            "website": bd.get("website", "") or "",
            "account_type": "DISCOVERY",
            "profile_picture_url": bd.get("profile_picture_url", "") or "",
            "followers_count": int(bd.get("followers_count", 0) or 0),
            "follows_count": int(bd.get("follows_count", 0) or 0),
            "media_count": int(bd.get("media_count", 0) or 0),
        }

        media_items: List[Dict[str, Any]] = []
        raw_media = (bd.get("media") or {}).get("data") or []
        for row in raw_media:
            # Missing like_count means the owner hid likes; keep None so UI doesn't lie with 0
            raw_likes = row.get("like_count")
            like_val = int(raw_likes) if isinstance(raw_likes, (int, float)) else 0
            likes_hidden = raw_likes is None
            media_items.append(
                {
                    "ig_media_id": str(row.get("id", "")),
                    "caption": row.get("caption", "") or "",
                    "media_type": row.get("media_type", "IMAGE"),
                    "media_product_type": row.get("media_product_type", "FEED"),
                    "media_url": row.get("media_url", "") or "",
                    "thumbnail_url": row.get("thumbnail_url", "") or row.get("media_url", "") or "",
                    "permalink": row.get("permalink", "") or "",
                    "timestamp": row.get("timestamp", "") or "",
                    "like_count": like_val,
                    "likes_hidden": likes_hidden,
                    "comments_count": int(row.get("comments_count", 0) or 0),
                    "views": int(row.get("view_count", 0) or 0),
                    "reach": 0,
                    "saved": 0,
                    "shares": 0,
                    "total_interactions": like_val + int(row.get("comments_count", 0) or 0),
                }
            )
        return {"profile": profile, "media": media_items}


# ----------------------------------------------------------------------
# Webhook Signature Verification & Payload Parsing
# ----------------------------------------------------------------------
def verify_webhook_signature(raw_body: bytes, signature_header: str, app_secret: str) -> bool:
    """Verify Meta's X-Hub-Signature-256 header using constant-time HMAC comparison."""
    if not app_secret or not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(
        app_secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature_header.strip())


def parse_webhook_payload(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Normalize Meta Instagram webhook events into internal event dicts."""
    events: List[Dict[str, Any]] = []
    if not isinstance(payload, dict):
        return events

    for entry in payload.get("entry") or []:
        # Field changes: comments, live_comments, mentions, story_insights
        for change in entry.get("changes") or []:
            field = change.get("field", "")
            value = change.get("value") or {}
            if field in ("comments", "live_comments"):
                sender = (value.get("from") or {}).get("username") or value.get("username") or "someone"
                text = value.get("text", "")
                media = value.get("media") or {}
                media_id = str(media.get("id") or value.get("media_id") or "")
                comment_id = str(value.get("id") or "")
                label = "New live comment" if field == "live_comments" else "New comment"
                events.append(
                    {
                        "event_type": "comment",
                        "severity": "info",
                        "title": f"{label} from @{sender}",
                        "body": text,
                        "username": sender,
                        "media_id": media_id,
                        "comment_id": comment_id,
                        "parent_id": value.get("parent_id"),
                        "payload": value,
                    }
                )
            elif field == "mentions":
                media_id = str(value.get("media_id") or "")
                comment_id = str(value.get("comment_id") or "")
                events.append(
                    {
                        "event_type": "mention",
                        "severity": "info",
                        "title": "Your account was @mentioned",
                        "body": f"Mention detected in media {media_id}" + (f" (comment {comment_id})" if comment_id else ""),
                        "username": "",
                        "media_id": media_id,
                        "payload": value,
                    }
                )
            elif field == "story_insights":
                media_id = str(value.get("media_id") or "")
                reach = value.get("reach", 0)
                replies = value.get("replies", 0)
                events.append(
                    {
                        "event_type": "story_insight",
                        "severity": "info",
                        "title": "Story insights archived",
                        "body": f"Reach: {reach} · Replies: {replies}",
                        "username": "",
                        "media_id": media_id,
                        "payload": value,
                    }
                )

        # Direct messages via Messaging API webhook
        for msg_event in entry.get("messaging") or []:
            message = msg_event.get("message") or {}
            if message.get("is_echo"):
                continue
            sender_id = str((msg_event.get("sender") or {}).get("id") or "unknown")
            text = message.get("text") or "[Attachment or reaction]"
            events.append(
                {
                    "event_type": "message",
                    "severity": "info",
                    "title": f"New DM from user {sender_id}",
                    "body": text,
                    "username": sender_id,
                    "media_id": "",
                    "payload": msg_event,
                }
            )

    return events


def extract_rate_limit_pct(usage_headers: Dict[str, Any]) -> Tuple[int, str]:
    """Return worst-case usage percentage from Meta headers."""
    worst = 0
    detail = ""
    app_usage = usage_headers.get("X-App-Usage")
    if isinstance(app_usage, dict):
        for k in ("call_count", "total_cputime", "total_time"):
            v = int(app_usage.get(k, 0) or 0)
            if v > worst:
                worst = v
                detail = f"{k}: {v}%"
    return worst, detail
