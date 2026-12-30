"""Realistic, clearly labeled DEMO dataset so the dashboard is rich right on first launch."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Dict, List

from app.db import Database
from app.diff_engine import compute_snapshot_diff


def _iso(days_ago: float = 0, hours_ago: float = 0) -> str:
    dt = datetime.now(timezone.utc) - timedelta(days=days_ago, hours=hours_ago)
    return dt.replace(microsecond=0).isoformat()


def seed_demo_data(db: Database) -> None:
    """Seed demo mode rows once (idempotent)."""
    if db.count_mode_rows("accounts", "demo") > 0:
        return

    mode = "demo"
    db.upsert_account(
        {
            "ig_user_id": "17841400987654321",
            "username": "arjun.frames",
            "name": "Arjun Mehta · Travel & Editorial",
            "biography": "Documenting light, craft & slow routes across India. Shot on film & digital.\nPrints & commissions: hello@arjunframes.in",
            "website": "https://arjunframes.in",
            "account_type": "CREATOR",
            "profile_picture_url": "/static/demo/avatar.jpg",
            "followers_count": 14820,
            "follows_count": 412,
            "media_count": 184,
            "last_synced_at": _iso(hours_ago=0.1),
        },
        mode,
    )

    # 30 days of follower growth & insights
    base_followers = 13960
    pattern = [
        (32, 6, 4820, 9140), (24, 5, 4390, 8210), (41, 8, 6910, 12840),
        (19, 4, 3810, 7420), (28, 7, 5120, 9870), (54, 6, 8640, 16210),
        (49, 9, 7980, 15100), (21, 5, 4120, 7900), (18, 6, 3690, 7120),
        (37, 4, 6240, 11880), (44, 7, 7310, 13920), (31, 6, 5490, 10240),
        (26, 8, 4910, 9380), (63, 5, 10210, 19840), (58, 7, 9460, 17910),
        (29, 6, 5320, 9950), (22, 5, 4280, 8040), (34, 4, 5890, 11020),
        (47, 8, 7820, 14760), (39, 6, 6610, 12490), (27, 5, 4870, 9260),
        (52, 7, 8940, 16820), (68, 6, 11420, 22310), (45, 9, 7740, 14680),
        (33, 5, 5780, 10940), (29, 4, 5210, 9880), (42, 6, 7180, 13540),
        (56, 7, 9240, 17610), (48, 5, 8190, 15480), (51, 4, 8860, 16920),
    ]
    total_net = sum(g - l for g, l, _, _ in pattern)
    running = 14820 - total_net
    daily_rows: List[Dict] = []
    for idx, (gained, lost, reach, views) in enumerate(pattern):
        day = (datetime.now(timezone.utc) - timedelta(days=29 - idx)).strftime("%Y-%m-%d")
        running += gained - lost
        daily_rows.append(
            {
                "day": day,
                "followers_count": running,
                "followers_gained": gained,
                "followers_lost": lost,
                "reach": reach,
                "views": views,
                "profile_views": int(reach * 0.11),
                "website_clicks": int(reach * 0.018),
                "accounts_engaged": int(reach * 0.094),
            }
        )
    db.upsert_insights_daily(daily_rows, mode)

    # Demographics
    db.replace_demographics(
        "city",
        [
            {"label": "Mumbai, India", "value": 3120},
            {"label": "Bengaluru, India", "value": 2480},
            {"label": "New Delhi, India", "value": 1940},
            {"label": "Jaipur, India", "value": 1180},
            {"label": "Kochi, India", "value": 890},
            {"label": "London, UK", "value": 640},
        ],
        mode,
    )
    db.replace_demographics(
        "country",
        [
            {"label": "India", "value": 10640},
            {"label": "United Kingdom", "value": 980},
            {"label": "United States", "value": 840},
            {"label": "UAE", "value": 610},
            {"label": "Singapore", "value": 470},
        ],
        mode,
    )
    db.replace_demographics(
        "age_gender",
        [
            {"label": "25-34 · All", "value": 6180},
            {"label": "18-24 · All", "value": 4120},
            {"label": "35-44 · All", "value": 2740},
            {"label": "45-54 · All", "value": 1180},
            {"label": "13-17 · All", "value": 600},
        ],
        mode,
    )

    # 6 editorial posts/reels using local generated assets
    posts = [
        {
            "ig_media_id": "demo_post_1",
            "caption": "Late afternoon geometry inside a quiet Jaipur courtyard. Sandstone holds warmth differently at 4:40 PM.",
            "media_type": "IMAGE",
            "media_product_type": "FEED",
            "media_url": "/static/demo/jaipur.jpg",
            "thumbnail_url": "/static/demo/jaipur.jpg",
            "permalink": "https://instagram.com/p/demo-jaipur",
            "timestamp": _iso(days_ago=1),
            "like_count": 1842,
            "comments_count": 64,
            "reach": 14210,
            "views": 21840,
            "saved": 318,
            "shares": 142,
            "total_interactions": 2366,
        },
        {
            "ig_media_id": "demo_post_2",
            "caption": "Slow mornings before the edit begins. Brass davara filter coffee and blank linen pages.",
            "media_type": "IMAGE",
            "media_product_type": "FEED",
            "media_url": "/static/demo/coffee.jpg",
            "thumbnail_url": "/static/demo/coffee.jpg",
            "permalink": "https://instagram.com/p/demo-coffee",
            "timestamp": _iso(days_ago=4),
            "like_count": 1294,
            "comments_count": 38,
            "reach": 9840,
            "views": 15210,
            "saved": 204,
            "shares": 88,
            "total_interactions": 1624,
        },
        {
            "ig_media_id": "demo_post_3",
            "caption": "Fort Kochi five minutes after the monsoon cleared. Wet stone and tungsten lanterns at blue hour.",
            "media_type": "VIDEO",
            "media_product_type": "REELS",
            "media_url": "/static/demo/monsoon.jpg",
            "thumbnail_url": "/static/demo/monsoon.jpg",
            "permalink": "https://instagram.com/reel/demo-monsoon",
            "timestamp": _iso(days_ago=7),
            "like_count": 2915,
            "comments_count": 112,
            "reach": 28490,
            "views": 48920,
            "saved": 612,
            "shares": 394,
            "total_interactions": 4033,
        },
        {
            "ig_media_id": "demo_post_4",
            "caption": "Where the highway bends beside the Zanskar. Zero cell signal for six hours and the clearest sky of the year.",
            "media_type": "CAROUSEL_ALBUM",
            "media_product_type": "FEED",
            "media_url": "/static/demo/ladakh.jpg",
            "thumbnail_url": "/static/demo/ladakh.jpg",
            "permalink": "https://instagram.com/p/demo-ladakh",
            "timestamp": _iso(days_ago=11),
            "like_count": 2410,
            "comments_count": 83,
            "reach": 19620,
            "views": 30450,
            "saved": 489,
            "shares": 218,
            "total_interactions": 3200,
        },
        {
            "ig_media_id": "demo_post_5",
            "caption": "Wheel-thrown terracotta in a family studio outside Pondicherry. Every mark stays visible after firing.",
            "media_type": "IMAGE",
            "media_product_type": "FEED",
            "media_url": "/static/demo/pottery.jpg",
            "thumbnail_url": "/static/demo/pottery.jpg",
            "permalink": "https://instagram.com/p/demo-pottery",
            "timestamp": _iso(days_ago=16),
            "like_count": 1576,
            "comments_count": 47,
            "reach": 11930,
            "views": 18240,
            "saved": 265,
            "shares": 110,
            "total_interactions": 1998,
        },
        {
            "ig_media_id": "demo_post_6",
            "caption": "5:42 AM on the ghats before the city wakes up. Still water, pale mist, wooden oars.",
            "media_type": "IMAGE",
            "media_product_type": "FEED",
            "media_url": "/static/demo/varanasi.jpg",
            "thumbnail_url": "/static/demo/varanasi.jpg",
            "permalink": "https://instagram.com/p/demo-varanasi",
            "timestamp": _iso(days_ago=22),
            "like_count": 2188,
            "comments_count": 71,
            "reach": 17320,
            "views": 26840,
            "saved": 412,
            "shares": 176,
            "total_interactions": 2847,
        },
    ]
    for p in posts:
        db.upsert_media(p, mode)

    # Sample comments across posts
    comments = [
        ("c_1", "demo_post_1", "ananya.k.studio", "The shadow cadence across those scalloped arches is unbelievable. Which focal length did you shoot?", 0.4, 14, False, ""),
        ("c_2", "demo_post_1", "rohan_travels", "Is this open to visitors before sunset? Heading to Jaipur next Friday!", 1.2, 6, True, "Yes! Go around 4 PM for the softest light and fewer crowds."),
        ("c_3", "demo_post_1", "promo_growth_bot", "DM us to get featured on our 100k page fast!", 2.0, 0, False, ""),
        ("c_4", "demo_post_3", "meera.nair", "Fort Kochi after rain literally smells like nostalgia. Saved this Reel immediately.", 5.1, 29, False, ""),
        ("c_5", "demo_post_3", "vikram.lens", "Color grading on the tungsten reflections is spot on. 35mm f/1.4?", 8.5, 11, True, "Thank you! Shot on 35mm f/2 handheld at ISO 1600."),
        ("c_6", "demo_post_4", "kabir.rides", "That exact stretch near Nimmu never gets old. Did you ride up in September?", 14.0, 8, False, ""),
        ("c_7", "demo_post_2", "divya.bakes", "Brass davara + travertine shadows = pure calm.", 22.0, 5, False, ""),
        ("c_8", "demo_post_5", "studio.mitti", "Thank you for documenting independent potters with such care!", 36.0, 17, True, "Honored to visit — your studio light made it effortless."),
        ("c_9", "demo_post_6", "siddharth.m", "Are fine-art prints of the Varanasi dawn frame available?", 48.0, 12, False, ""),
    ]
    for cid, mid, user, text, hrs, likes, replied, reply in comments:
        db.upsert_comment(
            {
                "ig_comment_id": cid,
                "ig_media_id": mid,
                "username": user,
                "text": text,
                "timestamp": _iso(hours_ago=hrs),
                "like_count": likes,
                "is_hidden": cid == "c_3",
                "is_replied": replied,
                "reply_text": reply,
            },
            mode,
        )

    # Sample activity feed events
    demo_events = [
        ("comment", "info", "New comment from @ananya.k.studio", "The shadow cadence across those scalloped arches is unbelievable. Which focal length did you shoot?", "ananya.k.studio", "demo_post_1", "webhook", 0.4),
        ("follower_gain", "success", "+51 new followers recorded today", "Official Insights total reached 14,820 followers (4 unfollows today, net +47).", "", "", "poller", 0.9),
        ("like_change", "info", "+64 new likes on Jaipur courtyard post", "Post likes moved from 1,778 → 1,842 since the previous check.", "", "demo_post_1", "poller", 1.8),
        ("mention", "info", "Your account was @mentioned", "Mention detected on @designindia.journal's weekend photography roundup.", "designindia.journal", "demo_post_3", "webhook", 3.5),
        ("message", "info", "New DM from @tara.editorial", "Hi Arjun! Would love to license two Jaipur frames for our spring print issue.", "tara.editorial", "", "webhook", 6.2),
        ("follower_loss", "warning", "4 unfollows detected in daily Insights", "Total lost count updated from official follows_and_unfollows metric. Upload a Meta JSON export to see exact usernames.", "", "", "poller", 11.4),
        ("diff_report", "success", "Snapshot diff completed", "Compared 2 exports: +4 gained, -2 lost, 3 not following back.", "", "", "export_diff", 18.0),
    ]
    for etype, sev, title, body, user, mid, src, hrs in demo_events:
        db.add_event(
            event_type=etype,
            severity=sev,
            title=title,
            body=body,
            username=user,
            media_id=mid,
            source=src,
            mode=mode,
            created_at=_iso(hours_ago=hrs),
        )

    # Two follower snapshots so the Diff engine shows real gained/lost/non-followers immediately
    prev_followers = [
        "ananya.k.studio", "rohan_travels", "meera.nair", "vikram.lens", "kabir.rides",
        "divya.bakes", "studio.mitti", "siddharth.m", "tara.editorial", "aravind.film",
        "nisha.visuals", "pranav.edits", "kriti.design", "old_account_99", "travel_ghost_2",
        "maya.clicks", "dev.roams", "shreya.art", "aditya.mono", "leela.prints",
    ]
    prev_following = [
        "ananya.k.studio", "rohan_travels", "meera.nair", "vikram.lens", "kabir.rides",
        "studio.mitti", "tara.editorial", "leica.india", "kinfolk", "magnumphotos",
        "old_account_99", "pranav.edits",
    ]
    curr_followers = [
        "ananya.k.studio", "rohan_travels", "meera.nair", "vikram.lens", "kabir.rides",
        "divya.bakes", "studio.mitti", "siddharth.m", "tara.editorial", "aravind.film",
        "nisha.visuals", "pranav.edits", "kriti.design",
        "maya.clicks", "dev.roams", "shreya.art", "aditya.mono", "leela.prints",
        "rhea.analog", "samar.frames", "ira.ceramics", "kunal.coast",
    ]
    curr_following = [
        "ananya.k.studio", "rohan_travels", "meera.nair", "vikram.lens", "kabir.rides",
        "studio.mitti", "tara.editorial", "leica.india", "kinfolk", "magnumphotos",
        "pranav.edits", "rhea.analog",
    ]

    snap1 = db.add_follower_snapshot(
        source_label="Meta Export — 14 days ago (Demo)",
        followers=prev_followers,
        following=prev_following,
        snapshot_type="meta_export",
        notes="Baseline demo snapshot",
        mode=mode,
        created_at=_iso(days_ago=14),
    )
    snap2 = db.add_follower_snapshot(
        source_label="Meta Export — Today (Demo)",
        followers=curr_followers,
        following=curr_following,
        snapshot_type="meta_export",
        notes="Latest demo snapshot",
        mode=mode,
        created_at=_iso(hours_ago=18),
    )
    diff = compute_snapshot_diff(
        curr_followers=snap2["followers"],
        curr_following=snap2["following"],
        prev_followers=snap1["followers"],
        prev_following=snap1["following"],
        prev_snapshot_id=snap1["id"],
        curr_snapshot_id=snap2["id"],
    )
    db.save_follower_diff(diff, mode, created_at=_iso(hours_ago=18))
    db.add_poll_log("demo_ready", "Demo workspace seeded with 6 posts & 30d insights", 0, 12, "")
