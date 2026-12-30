# IG Command Center

A personal, ban-safe command center for your **Instagram Business or Creator** account. Built on **Meta's Official Instagram Platform (Graph API v26.0 + Webhooks)** plus an **exact Meta Accounts Center JSON/ZIP follower diff engine** — zero unofficial scrapers, zero password storage.

## What You Get
- **Live Account Overview**: Followers, following, media count, 30-day follower gain/loss, reach, views, engagement rate, and audience demographics (age/gender, top cities, countries).
- **Real-Time Alerts & Activity Feed**:
  - Instant **Meta Webhook** support (`/webhooks/instagram`) with HMAC-SHA256 signature verification for new comments, live comments, `@mentions`, story insights, and DMs.
  - Rate-limit-aware background polling for `followers_count` deltas, post like-count deltas, and comment syncs.
  - **Multi-channel alerts**: Live browser feed (SSE) + Desktop notifications + Telegram Bot + Discord Webhook + SMTP Email.
- **Exact Follower & Unfollower Usernames (Zero Ban Risk)**:
  - Upload your official Meta Accounts Center export (`.zip`, `followers_1.json`, `following.json`, or plain CSV/text list).
  - Computes exact **New Followers**, **Lost Followers / Unfollowers**, **New Following**, **Unfollowed by You**, **Not Following Back**, **Fans**, and **Mutuals** — and lets you compare any two saved snapshots.
- **Post Insights & Comment Moderation**:
  - Browse every post/Reel with reach, views, likes, comments, saves, shares, and engagement rate.
  - Reply to, hide/unhide, or delete comments directly from the dashboard.
- **Official Publishing Studio**: Publish photo posts or Reels via Meta's 2-step container flow (using public HTTPS media URLs).
- **Demo Mode Included**: Clearly badged demo data (`@arjun.frames`) lets you explore and test every chart, diff, and live alert right away before plugging in your Meta credentials.
- **Export Everything**: One-click JSON and CSV downloads for events, media, comments, insights, and follower diffs.

## Download / Install Size
- **In this environment**: **0 MB** extra downloads (uses Python 3.12 stdlib + preinstalled `fastapi`, `uvicorn`, `pydantic`, `python-multipart`, `aiofiles`).
- **On a fresh computer**: `pip install -r requirements.txt` (~15–25 MB download, ~40–60 MB installed).

## Running Locally
```bash
cp .env.example .env
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```
Open `http://127.0.0.1:8000` in your browser.

## Connecting Your Real Account
1. Convert your Instagram account to **Creator** or **Business** (free inside Instagram settings).
2. Create a free app at [developers.facebook.com](https://developers.facebook.com) and add the **Instagram Platform** product.
3. Generate a long-lived access token with scopes such as `instagram_business_basic`, `instagram_business_manage_comments`, `instagram_business_manage_insights`, and `instagram_business_content_publish` (plus `instagram_business_manage_messages` if using DMs).
4. Open **Settings & Setup** in this dashboard, switch mode to **Live**, paste your token + App Secret + Verify Token, and click **Sync Now**.
5. For real-time webhooks, point Meta's Callback URL to `https://<your-public-domain>/webhooks/instagram` (using a cloud host or HTTPS tunnel).
