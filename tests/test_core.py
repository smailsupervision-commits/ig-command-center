"""Unit and API integration tests for IG Command Center."""

from __future__ import annotations

import hashlib
import hmac
import http.cookiejar
import io
import json
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import uvicorn

from app.config import is_masked_placeholder, mask_secret
from app.diff_engine import (
    compute_snapshot_diff,
    normalize_username,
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
from app.main import create_app


class CoreUnitTests(unittest.TestCase):
    def test_username_normalization(self) -> None:
        self.assertEqual(normalize_username("@Arjun.Frames "), "arjun.frames")
        self.assertEqual(normalize_username("https://www.instagram.com/_u/meera.nair?hl=en"), "meera.nair")
        self.assertEqual(normalize_username("https://instagram.com/kabir_rides/"), "kabir_rides")
        self.assertIsNone(normalize_username("invalid user with spaces"))

    def test_secret_masking(self) -> None:
        masked = mask_secret("EAABsbCS1iHgBO123456789xyzQ")
        self.assertTrue(masked.startswith("EAAB"))
        self.assertTrue(masked.endswith("xyzQ"))
        self.assertTrue(is_masked_placeholder(masked))
        self.assertFalse(is_masked_placeholder("REAL_NEW_TOKEN_9876"))

    def test_meta_json_both_formats(self) -> None:
        followers_json = [
            {"string_list_data": [{"href": "https://www.instagram.com/alice", "value": "alice"}]},
            {"string_list_data": [{"value": "bob"}]},
        ]
        f1, f2 = parse_json_handles(followers_json)
        self.assertEqual(f1, ["alice", "bob"])
        self.assertEqual(f2, [])

        # Newer Meta following.json format using "title"
        following_json = {
            "relationships_following": [
                {"title": "charlie", "string_list_data": [{"href": "https://www.instagram.com/_u/charlie"}]},
                {"string_list_data": [{"value": "alice"}]},
            ]
        }
        g1, g2 = parse_json_handles(following_json)
        self.assertEqual(g1, [])
        self.assertEqual(g2, ["alice", "charlie"])

    def test_meta_zip_and_diff(self) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr(
                "connections/followers_and_following/followers_1.json",
                json.dumps([
                    {"string_list_data": [{"value": "alice"}]},
                    {"string_list_data": [{"value": "diana"}]},
                ]),
            )
            zf.writestr(
                "connections/followers_and_following/following.json",
                json.dumps({
                    "relationships_following": [
                        {"title": "alice"},
                        {"title": "ghost_acct"},
                    ]
                }),
            )
        followers, following, matched = parse_meta_zip(buf.getvalue())
        self.assertEqual(followers, ["alice", "diana"])
        self.assertEqual(following, ["alice", "ghost_acct"])
        self.assertEqual(len(matched), 2)

        diff = compute_snapshot_diff(
            curr_followers=followers,
            curr_following=following,
            prev_followers=["alice", "bob"],
            prev_following=["alice", "bob"],
            prev_snapshot_id=1,
            curr_snapshot_id=2,
        )
        self.assertEqual(diff["gained"], ["diana"])
        self.assertEqual(diff["lost"], ["bob"])
        self.assertEqual(diff["not_following_back"], ["ghost_acct"])
        self.assertEqual(diff["fans"], ["diana"])
        self.assertEqual(diff["mutuals_count"], 1)

    def test_webhook_hmac_and_parse(self) -> None:
        secret = "top-secret-meta"
        payload = {
            "object": "instagram",
            "entry": [
                {
                    "changes": [
                        {
                            "field": "comments",
                            "value": {
                                "id": "cmt_99",
                                "text": "Stunning shot!",
                                "from": {"username": "rohit.lens"},
                                "media": {"id": "media_42"},
                            },
                        },
                        {
                            "field": "mentions",
                            "value": {"media_id": "media_77", "comment_id": "c_5"},
                        },
                    ],
                    "messaging": [
                        {
                            "sender": {"id": "123456"},
                            "message": {"text": "Hey, love your work!"},
                        }
                    ],
                }
            ],
        }
        raw = json.dumps(payload).encode("utf-8")
        good_sig = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        self.assertTrue(verify_webhook_signature(raw, good_sig, secret))
        self.assertFalse(verify_webhook_signature(raw, "sha256=deadbeef", secret))

        events = parse_webhook_payload(payload)
        self.assertEqual([e["event_type"] for e in events], ["comment", "mention", "message"])
        self.assertEqual(events[0]["username"], "rohit.lens")

    def test_text_handles(self) -> None:
        self.assertEqual(parse_text_handles("@one\ntwo, three\ninstagram.com/four"), ["four", "one", "three", "two"])

    def test_business_discovery_validation_and_parsing(self) -> None:
        ig_login_client = InstagramClient("tok", "12345", auth_mode="instagram_login")
        with self.assertRaises(InstagramAPIError):
            ig_login_client.get_business_discovery("natgeo")

        fb_client = InstagramClient("tok", "17841400000", auth_mode="facebook_login")
        with self.assertRaises(InstagramAPIError):
            fb_client.get_business_discovery("bad handle!")

        # Stub _request to verify parsing of Reels view_count & hidden like_count
        captured: dict = {}

        def fake_request(method, path, params=None, data=None):
            captured["path"] = path
            captured["fields"] = (params or {}).get("fields", "")
            return {
                "business_discovery": {
                    "id": "999",
                    "username": "natgeo",
                    "name": "National Geographic",
                    "followers_count": 280000000,
                    "follows_count": 150,
                    "media_count": 30000,
                    "media": {
                        "data": [
                            {
                                "id": "m1",
                                "caption": "Hidden likes Reel",
                                "media_type": "VIDEO",
                                "media_product_type": "REELS",
                                "comments_count": 42,
                                "view_count": 125000,
                            }
                        ]
                    },
                }
            }

        fb_client._request = fake_request  # type: ignore[method-assign]
        res = fb_client.get_business_discovery("@NatGeo", limit=10)
        self.assertEqual(captured["path"], "17841400000")
        self.assertIn("business_discovery.username(natgeo)", captured["fields"])
        self.assertEqual(res["profile"]["username"], "natgeo")
        self.assertEqual(res["profile"]["account_type"], "DISCOVERY")
        self.assertTrue(res["media"][0]["likes_hidden"])
        self.assertEqual(res["media"][0]["views"], 125000)
        self.assertEqual(res["media"][0]["comments_count"], 42)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _multipart_form(fields: dict[str, str]) -> tuple[bytes, str]:
    boundary = "----IGCCBoundary7MA4YWxkTrZu0gW"
    parts = []
    for k, v in fields.items():
        parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{k}"\r\n\r\n'
            f"{v}\r\n"
        )
    parts.append(f"--{boundary}--\r\n")
    return "".join(parts).encode("utf-8"), f"multipart/form-data; boundary={boundary}"


class ApiIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmp.name) / "test.db")
        self.app = create_app(db_path=self.db_path)
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        config = uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="error")
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        for _ in range(50):
            try:
                urllib.request.urlopen(f"{self.base}/api/health", timeout=0.5)
                break
            except Exception:
                time.sleep(0.05)
        self.cj = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))

    def tearDown(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def _req(
        self,
        method: str,
        path: str,
        *,
        json_body: dict | None = None,
        raw_body: bytes | None = None,
        headers: dict | None = None,
    ) -> tuple[int, str]:
        hdrs = dict(headers or {})
        data = raw_body
        if json_body is not None:
            data = json.dumps(json_body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=hdrs, method=method)
        try:
            with self.opener.open(req, timeout=5) as resp:
                return resp.status, resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8")

    def test_overview_and_demo_seed(self) -> None:
        code, txt = self._req("GET", "/api/overview?days=30")
        self.assertEqual(code, 200)
        data = json.loads(txt)
        self.assertEqual(data["mode"], "demo")
        self.assertEqual(data["account"]["username"], "arjun.frames")
        self.assertEqual(len(data["insights"]), 30)
        self.assertIsNotNone(data["latest_diff"])

    def test_snapshot_upload_and_export(self) -> None:
        body, ctype = _multipart_form({
            "source_label": "Manual Test Snapshot",
            "followers_text": "alice\nbob\ncarol",
            "following_text": "alice\ndave",
        })
        code, txt = self._req("POST", "/api/snapshots/upload", raw_body=body, headers={"Content-Type": ctype})
        self.assertEqual(code, 200)
        res = json.loads(txt)
        self.assertTrue(res["ok"])
        self.assertEqual(res["diff"]["not_following_back"], ["dave"])

        ecode, etxt = self._req("GET", "/api/export/diff?fmt=csv")
        self.assertEqual(ecode, 200)
        self.assertIn("dave", etxt)

    def test_comment_moderation_flow(self) -> None:
        code, txt = self._req("POST", "/api/comments/c_1/reply", json_body={"message": "Shot on 50mm f/1.8!"})
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(txt)["comment"]["reply_text"], "Shot on 50mm f/1.8!")

        code2, txt2 = self._req("POST", "/api/comments/c_1/hide", json_body={"hide": True})
        self.assertEqual(code2, 200)
        self.assertEqual(json.loads(txt2)["comment"]["is_hidden"], 1)

        code3, _ = self._req("DELETE", "/api/comments/c_3")
        self.assertEqual(code3, 200)

    def test_settings_mask_preservation(self) -> None:
        self._req(
            "PUT",
            "/api/settings",
            json_body={"updates": {"meta_app_secret": "supersecretvalue1234", "webhook_verify_token": "verify_me_12345"}},
        )
        _, txt = self._req("GET", "/api/settings")
        masked = json.loads(txt)["settings"]["meta_app_secret"]
        self.assertIn("••••", masked)

        # Submitting masked value should NOT overwrite real secret
        self._req("PUT", "/api/settings", json_body={"updates": {"meta_app_secret": masked}})
        self.assertEqual(self.app.state.db.get_setting("meta_app_secret"), "supersecretvalue1234")

        # Webhook GET challenge verification
        ok_code, ok_txt = self._req("GET", "/webhooks/instagram?hub.mode=subscribe&hub.verify_token=verify_me_12345&hub.challenge=CHAL99")
        self.assertEqual(ok_code, 200)
        self.assertEqual(ok_txt, "CHAL99")

        bad_code, _ = self._req("GET", "/webhooks/instagram?hub.mode=subscribe&hub.verify_token=wrong&hub.challenge=CHAL99")
        self.assertEqual(bad_code, 403)

    def test_webhook_hmac_endpoint(self) -> None:
        secret = "my_app_secret_9876"
        self._req("PUT", "/api/settings", json_body={"updates": {"meta_app_secret": secret}})
        body = json.dumps({
            "entry": [{
                "changes": [{
                    "field": "comments",
                    "value": {
                        "id": "wh_cmt_1",
                        "text": "Webhook hello!",
                        "from": {"username": "tester_ig"},
                        "media": {"id": "m_1"},
                    },
                }]
            }]
        }).encode("utf-8")
        bad_code, _ = self._req(
            "POST",
            "/webhooks/instagram",
            raw_body=body,
            headers={"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=bad"},
        )
        self.assertEqual(bad_code, 403)

        sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        good_code, good_txt = self._req(
            "POST",
            "/webhooks/instagram",
            raw_body=body,
            headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig},
        )
        self.assertEqual(good_code, 200)
        self.assertEqual(json.loads(good_txt)["processed"], 1)

    def test_pin_lock_auth(self) -> None:
        self._req("PUT", "/api/settings", json_body={"updates": {"dashboard_pin": "2468"}})
        locked, _ = self._req("GET", "/api/overview")
        self.assertEqual(locked, 401)
        bad, _ = self._req("POST", "/api/auth/login", json_body={"pin": "0000"})
        self.assertEqual(bad, 403)
        ok, _ = self._req("POST", "/api/auth/login", json_body={"pin": "2468"})
        self.assertEqual(ok, 200)
        unlocked, _ = self._req("GET", "/api/overview")
        self.assertEqual(unlocked, 200)

    def test_supervise_mode_settings(self) -> None:
        code, txt = self._req(
            "PUT",
            "/api/settings",
            json_body={"updates": {"supervise_mode": "username_discovery", "target_username": "@NatGeo "}},
        )
        self.assertEqual(code, 200)
        ov_code, ov_txt = self._req("GET", "/api/overview")
        self.assertEqual(ov_code, 200)
        ov = json.loads(ov_txt)
        self.assertEqual(ov["supervise_mode"], "username_discovery")
        self.assertEqual(ov["target_username"], "natgeo")


if __name__ == "__main__":
    unittest.main()
