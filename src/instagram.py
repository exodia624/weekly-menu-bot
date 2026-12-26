"""Instagram Login API client. Never log credentials, URLs, response bodies or IDs."""
from __future__ import annotations

import math
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence
from urllib.parse import urlsplit

import requests

ROOT_GRAPH = "https://graph.instagram.com"
GRAPH_VERSION = "v23.0"  # Preserve the version previously used by the bot.
_AUTH_CODES = {10, 102, 190, 200}
_CONTAINER_STATES = {"EXPIRED", "ERROR", "FINISHED", "IN_PROGRESS", "PUBLISHED"}


class InstagramPublishError(RuntimeError):
    """Safe-to-log API error, with a separate flag for ambiguous publish requests."""

    def __init__(
        self,
        message: str,
        *,
        code: int | None = None,
        status: int | None = None,
        is_ambiguous: bool = False,
        is_auth_error: bool = False,
    ):
        super().__init__(message)
        self.code = code
        self.status = status
        self.is_ambiguous = is_ambiguous
        self.is_auth_error = is_auth_error or code in _AUTH_CODES or status == 401


@dataclass(frozen=True)
class TokenHealth:
    valid: bool
    expires_at: datetime | None
    days_remaining: int | None
    severity: str
    message: str


@dataclass(frozen=True)
class RefreshedToken:
    token: str = field(repr=False)
    expires_at: datetime


def _integer(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 12:
        return int(value)
    return None


def _expiry(value: str) -> datetime | None:
    """Accept a UTC date (start of day, conservative) or timezone-aware ISO timestamp."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise InstagramPublishError("Invalid INSTAGRAM_TOKEN_EXPIRES_AT; use YYYY-MM-DD or a timezone-aware ISO timestamp.") from None
    if parsed.tzinfo is None:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise InstagramPublishError("Token expiry timestamp requires a timezone.")
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


class InstagramClient:
    def __init__(
        self,
        token: str,
        user_id: str,
        *,
        version: str | None = None,
        session: requests.Session | None = None,
        poll_seconds: float = 60,
        poll_attempts: int = 5,
    ):
        self._token = token.strip()
        self._user_id = str(user_id).strip()
        version = version or os.getenv("INSTAGRAM_API_VERSION") or os.getenv("META_GRAPH_VERSION") or GRAPH_VERSION
        if not self._token:
            raise InstagramPublishError("INSTAGRAM_ACCESS_TOKEN is missing.", is_auth_error=True)
        if not self._user_id.isascii() or not self._user_id.isdigit():
            raise InstagramPublishError("INSTAGRAM_USER_ID is missing or invalid.", is_auth_error=True)
        if not re.fullmatch(r"v\d+\.\d+", version):
            raise InstagramPublishError("Invalid INSTAGRAM_API_VERSION or META_GRAPH_VERSION.")
        if poll_attempts < 1 or poll_seconds < 0:
            raise ValueError("Invalid polling configuration.")
        self._base = f"{ROOT_GRAPH}/{version}"
        self._session = session or requests.Session()
        self._poll_seconds = poll_seconds
        self._poll_attempts = poll_attempts

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict | None = None,
        data: dict | None = None,
        publish: bool = False,
        unversioned: bool = False,
    ) -> dict:
        base = ROOT_GRAPH if unversioned else self._base
        try:
            response = self._session.request(
                method, f"{base}/{path}",
                params=params, data=data,
                headers={"Authorization": f"Bearer {self._token}"},
                timeout=(10, 45),
                allow_redirects=False,
            )
        except requests.RequestException:
            # Exception strings sometimes include URLs with credentials.
            raise InstagramPublishError(
                "Instagram API request failed (connection or timeout).",
                is_ambiguous=publish,
            ) from None
        status = response.status_code
        try:
            payload = response.json()
        except ValueError:
            raise InstagramPublishError(
                f"Instagram API returned non-JSON (HTTP {status}).",
                status=status,
                is_ambiguous=publish,
            ) from None
        if not isinstance(payload, dict):
            raise InstagramPublishError("Instagram returned an unexpected response shape.", status=status, is_ambiguous=publish)
        err = payload.get("error")
        if not 200 <= status < 300 or err:
            code = _integer(err.get("code")) if isinstance(err, dict) else None
            details = f"HTTP {status}" + (f", Meta code {code}" if code is not None else "")
            # Do not include the supplied error message, trace, body, URL or request.
            if code == 190:
                msg = "Instagram token is expired, revoked, or otherwise invalid. Renew it in Meta for Developers."
            elif code in _AUTH_CODES or status == 401:
                msg = "Instagram authorization failed; check token, account and permissions."
            else:
                msg = "Instagram API request was unsuccessful."
            # 5xx / undecodable publish response must never be blindly retried.
            raise InstagramPublishError(
                f"{msg} ({details})", code=code, status=status,
                is_ambiguous=publish and (status >= 500 or status in {408, 429} or not isinstance(err, dict)),
            )
        return payload

    @staticmethod
    def _id(payload: dict, *, publish: bool = False) -> str:
        value = payload.get("id")
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            raise InstagramPublishError("Instagram response did not return a valid ID.", is_ambiguous=publish)
        value = str(value)
        if not value.isascii() or not value.isdigit():
            raise InstagramPublishError("Instagram response did not return a valid ID.", is_ambiguous=publish)
        return value

    def _identity(self) -> None:
        payload = self._request("GET", "me", params={"fields": "user_id,id"})
        # Graph has returned both a flat object and single-item "data" envelope.
        rows = payload.get("data")
        if isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], dict):
            payload = rows[0]
        ids = {str(payload.get(k)) for k in ("user_id", "id") if payload.get(k) is not None}
        if self._user_id not in ids:
            raise InstagramPublishError(
                "Instagram token does not match the configured account; publishing blocked.",
                is_auth_error=True,
            )

    def _quota(self) -> tuple[int, int]:
        # Also checks that the token grants the publishing permission, without writing.
        payload = self._request(
            "GET", f"{self._user_id}/content_publishing_limit",
            params={"fields": "quota_usage,config"},
        )
        rows = payload.get("data")
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
            raise InstagramPublishError("Instagram publishing-limit check returned unexpected data.")
        used = _integer(rows[0].get("quota_usage"))
        config = rows[0].get("config")
        maximum = _integer(config.get("quota_total")) if isinstance(config, dict) else None
        if used is None or maximum is None or used < 0 or maximum < 1:
            raise InstagramPublishError("Instagram publishing-limit check returned unexpected data.")
        return used, maximum

    def check_health(
        self, expires_at: str | None = None, *, now: datetime | None = None,
    ) -> TokenHealth:
        """Read-only authentication and publishing-scope check.

        Expiry is optional operator metadata, not inferred from the token string.
        Live validity is always checked even if metadata says the token is expired.
        """
        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            raise ValueError("now must be timezone-aware.")
        try:
            self._identity()
            self._quota()
        except InstagramPublishError as exc:
            if exc.is_auth_error:
                return TokenHealth(False, None, None, "invalid", str(exc))
            raise
        try:
            expiry = _expiry(expires_at if expires_at is not None else os.getenv("INSTAGRAM_TOKEN_EXPIRES_AT", ""))
        except InstagramPublishError as exc:
            return TokenHealth(True, None, None, "unknown", str(exc))
        if expiry is None:
            return TokenHealth(
                True, None, None, "unknown",
                "Instagram token is valid now; set INSTAGRAM_TOKEN_EXPIRES_AT to enable advance renewal warnings.",
            )
        seconds = (expiry - now).total_seconds()
        remaining = math.ceil(seconds / 86400)
        if seconds <= 0:
            # A stale operator-entered expiry is not authoritative.
            return TokenHealth(True, expiry, remaining, "urgent", "Token still passes the live check but its recorded expiry has passed. Renew or correct the recorded expiry.")
        if remaining <= 7:
            return TokenHealth(True, expiry, remaining, "urgent", f"Instagram token expiry recorded in {remaining} day(s). Renew now.")
        if remaining <= 14:
            return TokenHealth(True, expiry, remaining, "warning", f"Instagram token expiry recorded in {remaining} day(s). Renew soon.")
        return TokenHealth(True, expiry, remaining, "ok", f"Instagram token is valid; recorded expiry in {remaining} day(s).")

    def preflight(self) -> None:
        """Ensure account identity and enough quota for one post before making writes."""
        self._identity()
        used, maximum = self._quota()
        if used >= maximum:
            raise InstagramPublishError("Instagram daily API publishing quota is exhausted. Try again later.")

    def container_status(self, container_id: str) -> str:
        container = self._id({"id": container_id})
        response = self._request("GET", container, params={"fields": "status_code"})
        status = response.get("status_code")
        if not isinstance(status, str) or status not in _CONTAINER_STATES:
            raise InstagramPublishError("Instagram container returned an unknown status.")
        return status

    def _wait_ready_many(self, containers: Sequence[str]) -> None:
        # Poll all outstanding containers in one pass per interval, rather than
        # spending up to five minutes serially on each carousel image.
        pending = list(containers)
        for attempt in range(self._poll_attempts):
            still_pending = []
            for container in pending:
                status = self.container_status(container)
                if status == "FINISHED":
                    continue
                if status != "IN_PROGRESS":
                    raise InstagramPublishError(f"Instagram container cannot be published ({status}).")
                still_pending.append(container)
            if not still_pending:
                return
            pending = still_pending
            if attempt + 1 < self._poll_attempts:
                time.sleep(self._poll_seconds)
        raise InstagramPublishError("Instagram container processing timed out before publishing.")

    def create_carousel(self, image_urls: Sequence[str], caption: str) -> str:
        """Create and verify all containers; no public post is made by this method."""
        if not 2 <= len(image_urls) <= 10:
            raise ValueError("Carousel must contain 2–10 items for compatibility with the existing API version.")
        if any(urlsplit(u).scheme != "https" or not urlsplit(u).hostname or urlsplit(u).username for u in image_urls):
            raise ValueError("Carousel images must have public HTTPS URLs without credentials.")
        if not caption.strip():
            raise ValueError("Carousel caption cannot be blank.")
        self.preflight()
        children = []
        for url in image_urls:
            payload = self._request(
                "POST", f"{self._user_id}/media",
                data={"image_url": url, "is_carousel_item": "true"},
            )
            children.append(self._id(payload))
        # Create children in input order, then wait for readiness.
        self._wait_ready_many(children)
        parent = self._id(self._request(
            "POST", f"{self._user_id}/media",
            data={"media_type": "CAROUSEL", "children": ",".join(children), "caption": caption},
        ))
        self._wait_ready_many([parent])
        return parent

    def publish(self, container_id: str) -> str:
        """Single publish request only. Caller must persist a durable pending journal first."""
        container = self._id({"id": container_id})
        return self._id(self._request(
            "POST", f"{self._user_id}/media_publish",
            data={"creation_id": container}, publish=True,
        ), publish=True)

    def refresh_long_lived(self) -> RefreshedToken:
        """Refresh only a valid long-lived token, returning the secret without logging it.

        Do not call unless the securely persisted replacement can be installed immediately.
        Meta requires a token at least 24 hours old with instagram_business_basic.
        """
        from datetime import timedelta

        self._identity()
        response = self._request(
            "GET", "refresh_access_token", unversioned=True,
            params={"grant_type": "ig_refresh_token", "access_token": self._token},
        )
        token = response.get("access_token")
        lifetime = _integer(response.get("expires_in"))
        if not isinstance(token, str) or not token.strip() or lifetime is None or lifetime <= 0:
            raise InstagramPublishError("Instagram refresh returned incomplete credentials; renew in the Meta dashboard.")
        return RefreshedToken(token, datetime.now(timezone.utc) + timedelta(seconds=lifetime))


def publish_carousel(
    image_urls: Sequence[str], caption: str, instagram_user_id: str, access_token: str,
) -> str:
    """Legacy wrapper. Not duplicate-safe; automated workflows must use a durable journal."""
    client = InstagramClient(access_token, instagram_user_id)
    return client.publish(client.create_carousel(image_urls, caption))


def raw_github_urls(paths: Sequence[Path], repository: str, ref: str) -> list[str]:
    """Legacy path helper for the old flat generated/ directory."""
    return [f"https://raw.githubusercontent.com/{repository}/{ref}/generated/{p.name}" for p in paths]
