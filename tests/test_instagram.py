from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import requests

from src.instagram import InstagramClient, InstagramPublishError
from src import token_health


TOKEN = "fake-private-token"
ACCOUNT = "123456"
NOW = datetime(2026, 12, 25, tzinfo=timezone.utc)


def response(payload=None, status=200, *, bad_json=False):
    result = MagicMock()
    result.status_code = status
    if bad_json:
        result.json.side_effect = ValueError("sensitive response")
    else:
        result.json.return_value = payload
    return result


IDENTITY = {"user_id": ACCOUNT, "id": "654321"}
QUOTA = {"data": [{"quota_usage": 1, "config": {"quota_total": 50}}]}


def client(*responses):
    session = MagicMock()
    session.request.side_effect = responses
    return InstagramClient(TOKEN, ACCOUNT, session=session, poll_seconds=0), session


class InstagramTests(unittest.TestCase):
    def test_health_14_and_7_day_warnings(self):
        for days, severity in [(15, "ok"), (14, "warning"), (7, "urgent"), (-1, "urgent")]:
            with self.subTest(days=days):
                api, session = client(response(IDENTITY), response(QUOTA))
                result = api.check_health((NOW + timedelta(days=days)).isoformat(), now=NOW)
                self.assertTrue(result.valid)
                self.assertEqual(result.days_remaining, days)
                self.assertEqual(result.severity, severity)
                self.assertEqual(session.request.call_count, 2)
                self.assertTrue(all(c.args[0] == "GET" for c in session.request.call_args_list))

    def test_health_unknown_expiry(self):
        api, _ = client(response(IDENTITY), response(QUOTA))
        result = api.check_health("", now=NOW)
        self.assertTrue(result.valid)
        self.assertEqual(result.severity, "unknown")
        self.assertIsNone(result.expires_at)

    def test_health_bad_expiry(self):
        api, _ = client(response(IDENTITY), response(QUOTA))
        result = api.check_health("private-bad-input", now=NOW)
        self.assertTrue(result.valid)
        self.assertEqual(result.severity, "unknown")
        self.assertNotIn("private-bad-input", result.message)

    def test_expired_token_redacted(self):
        api, session = client(response({"error": {"code": 190, "message": TOKEN}}, 400))
        result = api.check_health("", now=NOW)
        self.assertFalse(result.valid)
        self.assertEqual(result.severity, "invalid")
        self.assertIn("190", result.message)
        self.assertNotIn(TOKEN, result.message)
        self.assertEqual(session.request.call_count, 1)

    def test_wrong_account_blocks(self):
        api, session = client(response({"user_id": "9999"}))
        self.assertFalse(api.check_health("", now=NOW).valid)
        self.assertEqual(session.request.call_count, 1)

    def test_wrapped_identity_supported(self):
        api, _ = client(response({"data": [IDENTITY]}), response(QUOTA))
        self.assertTrue(api.check_health("", now=NOW).valid)

    def test_permission_revoked(self):
        api, _ = client(response(IDENTITY), response({"error": {"code": 200, "message": ACCOUNT}}, 403))
        result = api.check_health("", now=NOW)
        self.assertFalse(result.valid)
        self.assertNotIn(ACCOUNT, result.message)

    def test_quota_preflight_stops_container_creation(self):
        api, session = client(response(IDENTITY), response({"data": [{"quota_usage": 50, "config": {"quota_total": 50}}]}))
        with self.assertRaisesRegex(InstagramPublishError, "quota"):
            api.create_carousel(["https://example.com/1.jpg", "https://example.com/2.jpg"], "test")
        self.assertEqual(session.request.call_count, 2)

    def test_carousel_creates_ordered_children_and_waits_for_ready(self):
        api, session = client(
            response(IDENTITY), response(QUOTA),
            response({"id": "100"}), response({"id": "200"}),
            response({"status_code": "IN_PROGRESS"}), response({"status_code": "FINISHED"}),
            response({"status_code": "FINISHED"}),
            response({"id": "300"}), response({"status_code": "FINISHED"}),
            response({"id": "400"}),
        )
        self.assertEqual(api.create_carousel(["https://example.com/1.jpg", "https://example.com/2.jpg"], "test"), "300")
        calls = session.request.call_args_list
        self.assertEqual(calls[2].kwargs["data"]["image_url"], "https://example.com/1.jpg")
        self.assertEqual(calls[3].kwargs["data"]["image_url"], "https://example.com/2.jpg")
        self.assertEqual(calls[7].kwargs["data"]["children"], "100,200")
        self.assertFalse(any(c.args[1].endswith("/media_publish") for c in calls))
        self.assertEqual(api.publish("300"), "400")
        self.assertEqual(session.request.call_args.kwargs["data"]["creation_id"], "300")
        self.assertEqual(session.request.call_count, 10)
        self.assertNotIn(TOKEN, repr(calls[2].kwargs["data"]))
        self.assertEqual(calls[2].kwargs["headers"]["Authorization"], f"Bearer {TOKEN}")
        self.assertFalse(calls[2].kwargs["allow_redirects"])

    def test_container_error_blocks_publication(self):
        api, session = client(response(IDENTITY), response(QUOTA), response({"id": "100"}), response({"id": "200"}), response({"status_code": "ERROR"}))
        with self.assertRaisesRegex(InstagramPublishError, "ERROR"):
            api.create_carousel(["https://example.com/1.jpg", "https://example.com/2.jpg"], "test")
        self.assertFalse(any(c.args[1].endswith("/media_publish") for c in session.request.call_args_list))

    def test_publish_timeout_is_ambiguous_and_never_retried(self):
        api, session = client(requests.Timeout(f"private data {TOKEN} {ACCOUNT}"))
        with self.assertRaises(InstagramPublishError) as caught:
            api.publish("300")
        self.assertTrue(caught.exception.is_ambiguous)
        self.assertNotIn(TOKEN, str(caught.exception))
        self.assertNotIn(ACCOUNT, str(caught.exception))
        self.assertEqual(session.request.call_count, 1)

    def test_publish_5xx_and_non_json_ambiguous(self):
        for result in [response({"error": {"code": 2, "message": TOKEN}}, 500), response(status=200, bad_json=True), response({})]:
            with self.subTest():
                api, _ = client(result)
                with self.assertRaises(InstagramPublishError) as caught:
                    api.publish("300")
                self.assertTrue(caught.exception.is_ambiguous)
                self.assertNotIn(TOKEN, str(caught.exception))

    def test_publish_expired_token_is_auth_error(self):
        api, _ = client(response({"error": {"code": 190}}, 400))
        with self.assertRaises(InstagramPublishError) as caught:
            api.publish("300")
        self.assertTrue(caught.exception.is_auth_error)
        self.assertFalse(caught.exception.is_ambiguous)

    def test_status_read_for_reconciliation(self):
        api, _ = client(response({"status_code": "PUBLISHED"}))
        self.assertEqual(api.container_status("300"), "PUBLISHED")

    def test_refresh_endpoint_and_token_not_in_repr(self):
        api, session = client(response(IDENTITY), response({"access_token": "new-private-token", "expires_in": 5184000}))
        refreshed = api.refresh_long_lived()
        self.assertEqual(refreshed.token, "new-private-token")
        self.assertNotIn("new-private-token", repr(refreshed))
        self.assertEqual(session.request.call_args.args[1], "https://graph.instagram.com/refresh_access_token")
        self.assertEqual(session.request.call_args.kwargs["params"]["grant_type"], "ig_refresh_token")
        self.assertTrue(refreshed.expires_at > datetime.now(timezone.utc) + timedelta(days=59))

    @patch("src.token_health.subprocess.run")
    def test_refresh_secure_stdin(self, run):
        run.return_value.returncode = 0
        self.assertTrue(token_health._gh("secret", "set", "INSTAGRAM_ACCESS_TOKEN", body=TOKEN))
        self.assertNotIn(TOKEN, repr(run.call_args.args))
        self.assertEqual(run.call_args.kwargs["input"], TOKEN)
        self.assertFalse(run.call_args.kwargs["check"])

    @patch.dict("os.environ", {"GITHUB_ACTIONS": "true"})
    def test_refresh_refuses_ci(self):
        self.assertEqual(token_health.refresh_local("owner/repo", TOKEN, ACCOUNT), 1)

    @patch.dict("os.environ", {"INSTAGRAM_ACCESS_TOKEN": TOKEN, "INSTAGRAM_USER_ID": ACCOUNT})
    @patch("src.token_health.InstagramClient")
    def test_warning_and_unknown_expiry_fail_health_check(self, factory):
        instance = factory.return_value
        instance.check_health.return_value = MagicMock(valid=True, severity="warning", message="safe warning")
        self.assertEqual(token_health.main([]), 1)
        instance.check_health.return_value.severity = "unknown"
        self.assertEqual(token_health.main([]), 1)


if __name__ == "__main__":
    unittest.main()
