"""Meta Accounts Center JSON / ZIP export parser & exact follower diff engine."""

from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from typing import Any, Dict, List, Optional, Set, Tuple

USERNAME_RE = re.compile(r"^[a-z0-9._]{1,30}$")


def normalize_username(raw: str) -> Optional[str]:
    """Normalize an Instagram handle and strip URL prefixes or leading @."""
    if not raw:
        return None
    s = raw.strip()
    if "instagram.com/" in s:
        s = s.split("instagram.com/", 1)[1].split("?", 1)[0].split("/", 1)[0]
        if s == "_u":
            parts = raw.split("instagram.com/_u/", 1)
            if len(parts) == 2:
                s = parts[1].split("?", 1)[0].split("/", 1)[0]
    s = s.strip().lstrip("@").lower()
    if USERNAME_RE.match(s):
        return s
    return None


def _extract_handles_from_entry(entry: Any) -> List[str]:
    handles: List[str] = []
    if isinstance(entry, str):
        norm = normalize_username(entry)
        if norm:
            handles.append(norm)
        return handles
    if not isinstance(entry, dict):
        return handles

    # Meta's newer following.json format sometimes puts username in "title"
    title = entry.get("title")
    if isinstance(title, str) and title.strip():
        norm = normalize_username(title)
        if norm:
            handles.append(norm)

    for sld in entry.get("string_list_data") or []:
        if not isinstance(sld, dict):
            continue
        val = sld.get("value")
        href = sld.get("href")
        if isinstance(val, str) and val.strip():
            norm = normalize_username(val)
            if norm:
                handles.append(norm)
        elif isinstance(href, str) and href.strip():
            norm = normalize_username(href)
            if norm:
                handles.append(norm)

    for key in ("username", "handle", "value"):
        val = entry.get(key)
        if isinstance(val, str) and val.strip():
            norm = normalize_username(val)
            if norm:
                handles.append(norm)
    return handles


def parse_json_handles(data: Any) -> Tuple[List[str], List[str]]:
    """Return (followers, following) extracted from any Meta JSON export object.

    When the JSON clearly represents `relationships_following`, it populates
    the second tuple element; otherwise it populates the first.
    """
    followers: Set[str] = set()
    following: Set[str] = set()

    if isinstance(data, dict):
        if "relationships_following" in data and isinstance(data["relationships_following"], list):
            for entry in data["relationships_following"]:
                following.update(_extract_handles_from_entry(entry))
            return sorted(followers), sorted(following)

        if "followers" in data or "following" in data:
            for entry in data.get("followers") or []:
                followers.update(_extract_handles_from_entry(entry))
            for entry in data.get("following") or []:
                following.update(_extract_handles_from_entry(entry))
            return sorted(followers), sorted(following)

        # Generic list container (e.g., {"relationships_followers": [...]})
        for key, val in data.items():
            if isinstance(val, list):
                bucket = following if "following" in key.lower() else followers
                for entry in val:
                    bucket.update(_extract_handles_from_entry(entry))
        return sorted(followers), sorted(following)

    if isinstance(data, list):
        for entry in data:
            followers.update(_extract_handles_from_entry(entry))
    return sorted(followers), sorted(following)


def parse_text_handles(text: str) -> List[str]:
    """Parse newline- or comma-separated usernames (plain text or CSV)."""
    handles: Set[str] = set()
    cleaned = text.strip()
    if not cleaned:
        return []
    if "," in cleaned and "\n" in cleaned:
        reader = csv.reader(io.StringIO(cleaned))
        for row in reader:
            for cell in row:
                norm = normalize_username(cell)
                if norm and norm not in {"username", "handle", "account", "follower", "following"}:
                    handles.add(norm)
        if handles:
            return sorted(handles)
    for token in re.split(r"[\s,;]+", cleaned):
        norm = normalize_username(token)
        if norm and norm not in {"username", "handle", "account"}:
            handles.add(norm)
    return sorted(handles)


def parse_meta_zip(raw_bytes: bytes) -> Tuple[List[str], List[str], List[str]]:
    """Extract followers & following usernames from a Meta Accounts Center .zip export.

    Returns (followers, following, matched_filenames).
    """
    followers: Set[str] = set()
    following: Set[str] = set()
    matched: List[str] = []

    with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
        for info in zf.infolist():
            name = info.filename
            lower = name.lower()
            if not lower.endswith(".json"):
                continue
            base = lower.rsplit("/", 1)[-1]
            is_followers = base.startswith("followers") and "hashtag" not in base
            is_following = base.startswith("following") and "hashtag" not in base
            if not (is_followers or is_following):
                continue
            try:
                content = json.loads(zf.read(info).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            matched.append(name)
            f1, f2 = parse_json_handles(content)
            if is_following:
                following.update(f2 or f1)
            else:
                followers.update(f1 or f2)
    return sorted(followers), sorted(following), matched


def compute_snapshot_diff(
    curr_followers: List[str],
    curr_following: List[str],
    prev_followers: Optional[List[str]] = None,
    prev_following: Optional[List[str]] = None,
    prev_snapshot_id: Optional[int] = None,
    curr_snapshot_id: int = 0,
) -> Dict[str, Any]:
    """Compute exact username diffs between two follower/following snapshots."""
    cf = {u.lower().lstrip("@") for u in curr_followers if u}
    cg = {u.lower().lstrip("@") for u in curr_following if u}

    gained: List[str] = []
    lost: List[str] = []
    new_following: List[str] = []
    unfollowed_by_me: List[str] = []

    if prev_followers is not None:
        pf = {u.lower().lstrip("@") for u in prev_followers if u}
        gained = sorted(cf - pf)
        lost = sorted(pf - cf)

    if prev_following is not None:
        pg = {u.lower().lstrip("@") for u in prev_following if u}
        new_following = sorted(cg - pg)
        unfollowed_by_me = sorted(pg - cg)

    not_following_back = sorted(cg - cf) if (cf and cg) else []
    fans = sorted(cf - cg) if (cf and cg) else []
    mutuals_count = len(cf & cg) if (cf and cg) else 0

    return {
        "prev_snapshot_id": prev_snapshot_id,
        "curr_snapshot_id": curr_snapshot_id,
        "gained": gained,
        "lost": lost,
        "new_following": new_following,
        "unfollowed_by_me": unfollowed_by_me,
        "not_following_back": not_following_back,
        "fans": fans,
        "mutuals_count": mutuals_count,
    }
