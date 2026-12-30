"""Thread-safe SQLite database layer with parameterized queries."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional

from app.config import DB_PATH, DEFAULT_SETTINGS, SECRET_KEYS, env_defaults, mask_secret


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ig_user_id TEXT NOT NULL,
    username TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    biography TEXT NOT NULL DEFAULT '',
    website TEXT NOT NULL DEFAULT '',
    account_type TEXT NOT NULL DEFAULT 'CREATOR',
    profile_picture_url TEXT NOT NULL DEFAULT '',
    followers_count INTEGER NOT NULL DEFAULT 0,
    follows_count INTEGER NOT NULL DEFAULT 0,
    media_count INTEGER NOT NULL DEFAULT 0,
    mode TEXT NOT NULL DEFAULT 'demo',
    last_synced_at TEXT NOT NULL,
    UNIQUE(ig_user_id, mode)
);

CREATE TABLE IF NOT EXISTS insights_daily (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day TEXT NOT NULL,
    followers_count INTEGER NOT NULL DEFAULT 0,
    followers_gained INTEGER NOT NULL DEFAULT 0,
    followers_lost INTEGER NOT NULL DEFAULT 0,
    reach INTEGER NOT NULL DEFAULT 0,
    views INTEGER NOT NULL DEFAULT 0,
    profile_views INTEGER NOT NULL DEFAULT 0,
    website_clicks INTEGER NOT NULL DEFAULT 0,
    accounts_engaged INTEGER NOT NULL DEFAULT 0,
    mode TEXT NOT NULL DEFAULT 'demo',
    UNIQUE(day, mode)
);

CREATE TABLE IF NOT EXISTS demographics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dim_type TEXT NOT NULL,
    label TEXT NOT NULL,
    value INTEGER NOT NULL DEFAULT 0,
    mode TEXT NOT NULL DEFAULT 'demo',
    updated_at TEXT NOT NULL,
    UNIQUE(dim_type, label, mode)
);

CREATE TABLE IF NOT EXISTS media_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ig_media_id TEXT NOT NULL,
    caption TEXT NOT NULL DEFAULT '',
    media_type TEXT NOT NULL DEFAULT 'IMAGE',
    media_product_type TEXT NOT NULL DEFAULT 'FEED',
    media_url TEXT NOT NULL DEFAULT '',
    thumbnail_url TEXT NOT NULL DEFAULT '',
    permalink TEXT NOT NULL DEFAULT '',
    timestamp TEXT NOT NULL,
    like_count INTEGER NOT NULL DEFAULT 0,
    comments_count INTEGER NOT NULL DEFAULT 0,
    reach INTEGER NOT NULL DEFAULT 0,
    views INTEGER NOT NULL DEFAULT 0,
    saved INTEGER NOT NULL DEFAULT 0,
    shares INTEGER NOT NULL DEFAULT 0,
    total_interactions INTEGER NOT NULL DEFAULT 0,
    mode TEXT NOT NULL DEFAULT 'demo',
    last_polled_at TEXT NOT NULL,
    UNIQUE(ig_media_id, mode)
);

CREATE TABLE IF NOT EXISTS comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ig_comment_id TEXT NOT NULL,
    ig_media_id TEXT NOT NULL,
    parent_id TEXT,
    username TEXT NOT NULL,
    text TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    like_count INTEGER NOT NULL DEFAULT 0,
    is_hidden INTEGER NOT NULL DEFAULT 0,
    is_replied INTEGER NOT NULL DEFAULT 0,
    reply_text TEXT NOT NULL DEFAULT '',
    mode TEXT NOT NULL DEFAULT 'demo',
    UNIQUE(ig_comment_id, mode)
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'info',
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    username TEXT NOT NULL DEFAULT '',
    media_id TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    is_read INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'poller',
    mode TEXT NOT NULL DEFAULT 'demo',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS follower_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_label TEXT NOT NULL,
    snapshot_type TEXT NOT NULL DEFAULT 'meta_export',
    follower_count INTEGER NOT NULL DEFAULT 0,
    following_count INTEGER NOT NULL DEFAULT 0,
    followers_json TEXT NOT NULL DEFAULT '[]',
    following_json TEXT NOT NULL DEFAULT '[]',
    notes TEXT NOT NULL DEFAULT '',
    mode TEXT NOT NULL DEFAULT 'demo',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS follower_diffs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    prev_snapshot_id INTEGER,
    curr_snapshot_id INTEGER NOT NULL,
    gained_json TEXT NOT NULL DEFAULT '[]',
    lost_json TEXT NOT NULL DEFAULT '[]',
    new_following_json TEXT NOT NULL DEFAULT '[]',
    unfollowed_by_me_json TEXT NOT NULL DEFAULT '[]',
    not_following_back_json TEXT NOT NULL DEFAULT '[]',
    fans_json TEXT NOT NULL DEFAULT '[]',
    mutuals_count INTEGER NOT NULL DEFAULT 0,
    mode TEXT NOT NULL DEFAULT 'demo',
    created_at TEXT NOT NULL,
    FOREIGN KEY(prev_snapshot_id) REFERENCES follower_snapshots(id) ON DELETE SET NULL,
    FOREIGN KEY(curr_snapshot_id) REFERENCES follower_snapshots(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS notification_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id INTEGER,
    channel TEXT NOT NULL,
    status TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY(event_id) REFERENCES events(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS poll_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    status TEXT NOT NULL,
    endpoint_summary TEXT NOT NULL DEFAULT '',
    requests_used INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    error_message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_mode_created ON events(mode, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_events_unread ON events(mode, is_read);
CREATE INDEX IF NOT EXISTS idx_media_mode_ts ON media_items(mode, timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_comments_media ON comments(mode, ig_media_id, timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_insights_mode_day ON insights_daily(mode, day ASC);
"""


class Database:
    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path else DB_PATH
        self._lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self._connect()
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self.connection() as conn:
            conn.executescript(SCHEMA_SQL)
            now = utc_now_iso()
            defaults = env_defaults()
            for key, val in defaults.items():
                conn.execute(
                    "INSERT OR IGNORE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                    (key, val, now),
                )

    # ------------------------------------------------------------------
    # Settings
    # ------------------------------------------------------------------
    def get_settings(self, masked: bool = False) -> Dict[str, str]:
        with self.connection() as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
        data = dict(DEFAULT_SETTINGS)
        for row in rows:
            data[row["key"]] = row["value"]
        if masked:
            for key in SECRET_KEYS:
                if key in data and data[key]:
                    data[key] = mask_secret(data[key])
        return data

    def get_setting(self, key: str, default: str = "") -> str:
        with self.connection() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def update_settings(self, updates: Dict[str, str]) -> Dict[str, str]:
        now = utc_now_iso()
        with self.connection() as conn:
            for key, val in updates.items():
                if key not in DEFAULT_SETTINGS:
                    continue
                conn.execute(
                    """
                    INSERT INTO settings (key, value, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                    """,
                    (key, str(val), now),
                )
        return self.get_settings(masked=False)

    def current_mode(self) -> str:
        mode = self.get_setting("app_mode", "demo").lower()
        return "live" if mode == "live" else "demo"

    # ------------------------------------------------------------------
    # Account
    # ------------------------------------------------------------------
    def upsert_account(self, account: Dict[str, Any], mode: str) -> None:
        now = account.get("last_synced_at") or utc_now_iso()
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO accounts (
                    ig_user_id, username, name, biography, website, account_type,
                    profile_picture_url, followers_count, follows_count, media_count,
                    mode, last_synced_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(ig_user_id, mode) DO UPDATE SET
                    username = excluded.username,
                    name = excluded.name,
                    biography = excluded.biography,
                    website = excluded.website,
                    account_type = excluded.account_type,
                    profile_picture_url = excluded.profile_picture_url,
                    followers_count = excluded.followers_count,
                    follows_count = excluded.follows_count,
                    media_count = excluded.media_count,
                    last_synced_at = excluded.last_synced_at
                """,
                (
                    str(account.get("ig_user_id", "")),
                    str(account.get("username", "")),
                    str(account.get("name", "")),
                    str(account.get("biography", "")),
                    str(account.get("website", "")),
                    str(account.get("account_type", "CREATOR")),
                    str(account.get("profile_picture_url", "")),
                    int(account.get("followers_count", 0) or 0),
                    int(account.get("follows_count", 0) or 0),
                    int(account.get("media_count", 0) or 0),
                    mode,
                    now,
                ),
            )

    def get_account(self, mode: str) -> Optional[Dict[str, Any]]:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM accounts WHERE mode = ? ORDER BY last_synced_at DESC LIMIT 1",
                (mode,),
            ).fetchone()
        return dict(row) if row else None

    # ------------------------------------------------------------------
    # Insights & Demographics
    # ------------------------------------------------------------------
    def upsert_insights_daily(self, rows: Iterable[Dict[str, Any]], mode: str) -> None:
        with self.connection() as conn:
            for item in rows:
                conn.execute(
                    """
                    INSERT INTO insights_daily (
                        day, followers_count, followers_gained, followers_lost,
                        reach, views, profile_views, website_clicks, accounts_engaged, mode
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(day, mode) DO UPDATE SET
                        followers_count = excluded.followers_count,
                        followers_gained = excluded.followers_gained,
                        followers_lost = excluded.followers_lost,
                        reach = excluded.reach,
                        views = excluded.views,
                        profile_views = excluded.profile_views,
                        website_clicks = excluded.website_clicks,
                        accounts_engaged = excluded.accounts_engaged
                    """,
                    (
                        item["day"],
                        int(item.get("followers_count", 0) or 0),
                        int(item.get("followers_gained", 0) or 0),
                        int(item.get("followers_lost", 0) or 0),
                        int(item.get("reach", 0) or 0),
                        int(item.get("views", 0) or 0),
                        int(item.get("profile_views", 0) or 0),
                        int(item.get("website_clicks", 0) or 0),
                        int(item.get("accounts_engaged", 0) or 0),
                        mode,
                    ),
                )

    def get_insights_daily(self, mode: str, days: int = 30) -> List[Dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM (
                    SELECT * FROM insights_daily WHERE mode = ? ORDER BY day DESC LIMIT ?
                ) ORDER BY day ASC
                """,
                (mode, int(days)),
            ).fetchall()
        return [dict(r) for r in rows]

    def replace_demographics(self, dim_type: str, items: Iterable[Dict[str, Any]], mode: str) -> None:
        now = utc_now_iso()
        with self.connection() as conn:
            conn.execute(
                "DELETE FROM demographics WHERE dim_type = ? AND mode = ?",
                (dim_type, mode),
            )
            for item in items:
                conn.execute(
                    """
                    INSERT INTO demographics (dim_type, label, value, mode, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (dim_type, str(item["label"]), int(item.get("value", 0) or 0), mode, now),
                )

    def get_demographics(self, mode: str) -> Dict[str, List[Dict[str, Any]]]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT dim_type, label, value FROM demographics WHERE mode = ? ORDER BY value DESC",
                (mode,),
            ).fetchall()
        grouped: Dict[str, List[Dict[str, Any]]] = {"city": [], "country": [], "age_gender": []}
        for r in rows:
            grouped.setdefault(r["dim_type"], []).append(
                {"label": r["label"], "value": r["value"]}
            )
        return grouped

    # ------------------------------------------------------------------
    # Media
    # ------------------------------------------------------------------
    def upsert_media(self, item: Dict[str, Any], mode: str) -> Optional[Dict[str, Any]]:
        """Upsert a media item and return the previous record if it existed."""
        now = item.get("last_polled_at") or utc_now_iso()
        ig_media_id = str(item["ig_media_id"])
        with self.connection() as conn:
            prev_row = conn.execute(
                "SELECT * FROM media_items WHERE ig_media_id = ? AND mode = ?",
                (ig_media_id, mode),
            ).fetchone()
            prev = dict(prev_row) if prev_row else None
            conn.execute(
                """
                INSERT INTO media_items (
                    ig_media_id, caption, media_type, media_product_type, media_url,
                    thumbnail_url, permalink, timestamp, like_count, comments_count,
                    reach, views, saved, shares, total_interactions, mode, last_polled_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(ig_media_id, mode) DO UPDATE SET
                    caption = excluded.caption,
                    media_type = excluded.media_type,
                    media_product_type = excluded.media_product_type,
                    media_url = excluded.media_url,
                    thumbnail_url = excluded.thumbnail_url,
                    permalink = excluded.permalink,
                    like_count = excluded.like_count,
                    comments_count = excluded.comments_count,
                    reach = excluded.reach,
                    views = excluded.views,
                    saved = excluded.saved,
                    shares = excluded.shares,
                    total_interactions = excluded.total_interactions,
                    last_polled_at = excluded.last_polled_at
                """,
                (
                    ig_media_id,
                    str(item.get("caption", "")),
                    str(item.get("media_type", "IMAGE")),
                    str(item.get("media_product_type", "FEED")),
                    str(item.get("media_url", "")),
                    str(item.get("thumbnail_url", "")),
                    str(item.get("permalink", "")),
                    str(item.get("timestamp", now)),
                    int(item.get("like_count", 0) or 0),
                    int(item.get("comments_count", 0) or 0),
                    int(item.get("reach", 0) or 0),
                    int(item.get("views", 0) or 0),
                    int(item.get("saved", 0) or 0),
                    int(item.get("shares", 0) or 0),
                    int(item.get("total_interactions", 0) or 0),
                    mode,
                    now,
                ),
            )
        return prev

    def list_media(self, mode: str, limit: int = 50) -> List[Dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM media_items WHERE mode = ? ORDER BY timestamp DESC LIMIT ?",
                (mode, int(limit)),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_media(self, ig_media_id: str, mode: str) -> Optional[Dict[str, Any]]:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM media_items WHERE ig_media_id = ? AND mode = ?",
                (ig_media_id, mode),
            ).fetchone()
        return dict(row) if row else None

    # ------------------------------------------------------------------
    # Comments
    # ------------------------------------------------------------------
    def upsert_comment(self, item: Dict[str, Any], mode: str) -> bool:
        """Upsert a comment. Returns True if newly inserted."""
        ig_comment_id = str(item["ig_comment_id"])
        with self.connection() as conn:
            exists = conn.execute(
                "SELECT id FROM comments WHERE ig_comment_id = ? AND mode = ?",
                (ig_comment_id, mode),
            ).fetchone()
            conn.execute(
                """
                INSERT INTO comments (
                    ig_comment_id, ig_media_id, parent_id, username, text,
                    timestamp, like_count, is_hidden, is_replied, reply_text, mode
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(ig_comment_id, mode) DO UPDATE SET
                    text = excluded.text,
                    like_count = excluded.like_count,
                    is_hidden = excluded.is_hidden,
                    is_replied = COALESCE(MAX(comments.is_replied, excluded.is_replied), 0),
                    reply_text = CASE
                        WHEN excluded.reply_text != '' THEN excluded.reply_text
                        ELSE comments.reply_text
                    END
                """,
                (
                    ig_comment_id,
                    str(item.get("ig_media_id", "")),
                    item.get("parent_id"),
                    str(item.get("username", "unknown")),
                    str(item.get("text", "")),
                    str(item.get("timestamp", utc_now_iso())),
                    int(item.get("like_count", 0) or 0),
                    1 if item.get("is_hidden") else 0,
                    1 if item.get("is_replied") else 0,
                    str(item.get("reply_text", "")),
                    mode,
                ),
            )
        return exists is None

    def list_comments(
        self,
        mode: str,
        ig_media_id: Optional[str] = None,
        search: str = "",
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        query = """
            SELECT c.*, m.caption AS media_caption, m.thumbnail_url AS media_thumb, m.media_url AS media_url
            FROM comments c
            LEFT JOIN media_items m
                ON m.ig_media_id = c.ig_media_id AND m.mode = c.mode
            WHERE c.mode = ?
        """
        params: List[Any] = [mode]
        if ig_media_id:
            query += " AND c.ig_media_id = ?"
            params.append(ig_media_id)
        if search:
            query += " AND (c.text LIKE ? OR c.username LIKE ?)"
            like = f"%{search}%"
            params.extend([like, like])
        query += " ORDER BY c.timestamp DESC LIMIT ?"
        params.append(int(limit))
        with self.connection() as conn:
            rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]

    def get_comment(self, ig_comment_id: str, mode: str) -> Optional[Dict[str, Any]]:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM comments WHERE ig_comment_id = ? AND mode = ?",
                (ig_comment_id, mode),
            ).fetchone()
        return dict(row) if row else None

    def update_comment_state(
        self,
        ig_comment_id: str,
        mode: str,
        *,
        is_hidden: Optional[bool] = None,
        reply_text: Optional[str] = None,
    ) -> None:
        with self.connection() as conn:
            if is_hidden is not None:
                conn.execute(
                    "UPDATE comments SET is_hidden = ? WHERE ig_comment_id = ? AND mode = ?",
                    (1 if is_hidden else 0, ig_comment_id, mode),
                )
            if reply_text is not None:
                conn.execute(
                    "UPDATE comments SET is_replied = 1, reply_text = ? WHERE ig_comment_id = ? AND mode = ?",
                    (reply_text, ig_comment_id, mode),
                )

    def delete_comment_local(self, ig_comment_id: str, mode: str) -> None:
        with self.connection() as conn:
            conn.execute(
                "DELETE FROM comments WHERE ig_comment_id = ? AND mode = ?",
                (ig_comment_id, mode),
            )

    # ------------------------------------------------------------------
    # Events / Activity Alerts
    # ------------------------------------------------------------------
    def add_event(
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
        mode: str = "demo",
        created_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        ts = created_at or utc_now_iso()
        payload_str = json.dumps(payload or {}, ensure_ascii=False)
        with self.connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO events (
                    event_type, severity, title, body, username, media_id,
                    payload_json, is_read, source, mode, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                """,
                (event_type, severity, title, body, username, media_id, payload_str, source, mode, ts),
            )
            event_id = cur.lastrowid
        return {
            "id": event_id,
            "event_type": event_type,
            "severity": severity,
            "title": title,
            "body": body,
            "username": username,
            "media_id": media_id,
            "payload": payload or {},
            "is_read": 0,
            "source": source,
            "mode": mode,
            "created_at": ts,
        }

    def list_events(
        self,
        mode: str,
        event_type: str = "",
        unread_only: bool = False,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        query = "SELECT * FROM events WHERE mode = ?"
        params: List[Any] = [mode]
        if event_type:
            query += " AND event_type = ?"
            params.append(event_type)
        if unread_only:
            query += " AND is_read = 0"
        query += " ORDER BY created_at DESC, id DESC LIMIT ?"
        params.append(int(limit))
        with self.connection() as conn:
            rows = conn.execute(query, params).fetchall()
        results: List[Dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            try:
                item["payload"] = json.loads(item.get("payload_json") or "{}")
            except json.JSONDecodeError:
                item["payload"] = {}
            results.append(item)
        return results

    def unread_event_count(self, mode: str) -> int:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM events WHERE mode = ? AND is_read = 0",
                (mode,),
            ).fetchone()
        return int(row["cnt"]) if row else 0

    def mark_events_read(self, mode: str, event_id: Optional[int] = None) -> int:
        with self.connection() as conn:
            if event_id is not None:
                cur = conn.execute(
                    "UPDATE events SET is_read = 1 WHERE id = ? AND mode = ?",
                    (int(event_id), mode),
                )
            else:
                cur = conn.execute(
                    "UPDATE events SET is_read = 1 WHERE mode = ? AND is_read = 0",
                    (mode,),
                )
            return cur.rowcount

    # ------------------------------------------------------------------
    # Follower Snapshots & Diffs
    # ------------------------------------------------------------------
    def add_follower_snapshot(
        self,
        *,
        source_label: str,
        followers: List[str],
        following: List[str],
        snapshot_type: str = "meta_export",
        notes: str = "",
        mode: str = "demo",
        created_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        ts = created_at or utc_now_iso()
        followers_sorted = sorted(set(u.strip().lower().lstrip("@") for u in followers if u and u.strip()))
        following_sorted = sorted(set(u.strip().lower().lstrip("@") for u in following if u and u.strip()))
        with self.connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO follower_snapshots (
                    source_label, snapshot_type, follower_count, following_count,
                    followers_json, following_json, notes, mode, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    source_label,
                    snapshot_type,
                    len(followers_sorted),
                    len(following_sorted),
                    json.dumps(followers_sorted),
                    json.dumps(following_sorted),
                    notes,
                    mode,
                    ts,
                ),
            )
            snap_id = cur.lastrowid
        return {
            "id": snap_id,
            "source_label": source_label,
            "snapshot_type": snapshot_type,
            "follower_count": len(followers_sorted),
            "following_count": len(following_sorted),
            "followers": followers_sorted,
            "following": following_sorted,
            "notes": notes,
            "mode": mode,
            "created_at": ts,
        }

    def list_follower_snapshots(self, mode: str, include_lists: bool = False) -> List[Dict[str, Any]]:
        cols = (
            "*"
            if include_lists
            else "id, source_label, snapshot_type, follower_count, following_count, notes, mode, created_at"
        )
        with self.connection() as conn:
            rows = conn.execute(
                f"SELECT {cols} FROM follower_snapshots WHERE mode = ? ORDER BY created_at DESC, id DESC",
                (mode,),
            ).fetchall()
        out: List[Dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            if include_lists:
                item["followers"] = json.loads(item.pop("followers_json", "[]"))
                item["following"] = json.loads(item.pop("following_json", "[]"))
            out.append(item)
        return out

    def get_follower_snapshot(self, snapshot_id: int, mode: str) -> Optional[Dict[str, Any]]:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM follower_snapshots WHERE id = ? AND mode = ?",
                (int(snapshot_id), mode),
            ).fetchone()
        if not row:
            return None
        item = dict(row)
        item["followers"] = json.loads(item.pop("followers_json", "[]"))
        item["following"] = json.loads(item.pop("following_json", "[]"))
        return item

    def get_latest_snapshot_pair(self, mode: str) -> List[Dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM follower_snapshots WHERE mode = ? ORDER BY created_at DESC, id DESC LIMIT 2",
                (mode,),
            ).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["followers"] = json.loads(item.pop("followers_json", "[]"))
            item["following"] = json.loads(item.pop("following_json", "[]"))
            out.append(item)
        return out

    def save_follower_diff(self, diff: Dict[str, Any], mode: str, created_at: Optional[str] = None) -> Dict[str, Any]:
        ts = created_at or utc_now_iso()
        with self.connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO follower_diffs (
                    prev_snapshot_id, curr_snapshot_id,
                    gained_json, lost_json, new_following_json, unfollowed_by_me_json,
                    not_following_back_json, fans_json, mutuals_count, mode, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    diff.get("prev_snapshot_id"),
                    int(diff["curr_snapshot_id"]),
                    json.dumps(diff.get("gained", [])),
                    json.dumps(diff.get("lost", [])),
                    json.dumps(diff.get("new_following", [])),
                    json.dumps(diff.get("unfollowed_by_me", [])),
                    json.dumps(diff.get("not_following_back", [])),
                    json.dumps(diff.get("fans", [])),
                    int(diff.get("mutuals_count", 0)),
                    mode,
                    ts,
                ),
            )
            diff_id = cur.lastrowid
        return {**diff, "id": diff_id, "mode": mode, "created_at": ts}

    def get_latest_diff(self, mode: str) -> Optional[Dict[str, Any]]:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM follower_diffs WHERE mode = ? ORDER BY created_at DESC, id DESC LIMIT 1",
                (mode,),
            ).fetchone()
        if not row:
            return None
        return self._decode_diff_row(row)

    def list_diffs(self, mode: str, limit: int = 20) -> List[Dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM follower_diffs WHERE mode = ? ORDER BY created_at DESC, id DESC LIMIT ?",
                (mode, int(limit)),
            ).fetchall()
        return [self._decode_diff_row(r) for r in rows]

    @staticmethod
    def _decode_diff_row(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "prev_snapshot_id": row["prev_snapshot_id"],
            "curr_snapshot_id": row["curr_snapshot_id"],
            "gained": json.loads(row["gained_json"]),
            "lost": json.loads(row["lost_json"]),
            "new_following": json.loads(row["new_following_json"]),
            "unfollowed_by_me": json.loads(row["unfollowed_by_me_json"]),
            "not_following_back": json.loads(row["not_following_back_json"]),
            "fans": json.loads(row["fans_json"]),
            "mutuals_count": row["mutuals_count"],
            "mode": row["mode"],
            "created_at": row["created_at"],
        }

    # ------------------------------------------------------------------
    # Logs
    # ------------------------------------------------------------------
    def add_notification_log(self, event_id: Optional[int], channel: str, status: str, detail: str = "") -> None:
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO notification_logs (event_id, channel, status, detail, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (event_id, channel, status, detail[:500], utc_now_iso()),
            )

    def list_notification_logs(self, limit: int = 40) -> List[Dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM notification_logs ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [dict(r) for r in rows]

    def add_poll_log(
        self,
        status: str,
        endpoint_summary: str,
        requests_used: int = 0,
        duration_ms: int = 0,
        error_message: str = "",
    ) -> None:
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO poll_logs (status, endpoint_summary, requests_used, duration_ms, error_message, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (status, endpoint_summary, requests_used, duration_ms, error_message[:500], utc_now_iso()),
            )

    def get_last_poll_log(self) -> Optional[Dict[str, Any]]:
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM poll_logs ORDER BY id DESC LIMIT 1").fetchone()
        return dict(row) if row else None

    def count_mode_rows(self, table: str, mode: str) -> int:
        allowed = {"accounts", "insights_daily", "media_items", "comments", "events", "follower_snapshots"}
        if table not in allowed:
            raise ValueError(f"Unsupported table: {table}")
        with self.connection() as conn:
            row = conn.execute(f"SELECT COUNT(*) AS cnt FROM {table} WHERE mode = ?", (mode,)).fetchone()
        return int(row["cnt"]) if row else 0
