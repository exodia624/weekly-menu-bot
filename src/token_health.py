"""Read-only token check for CI, plus optional local, owner-approved refresh."""
from __future__ import annotations

import argparse
import getpass
import os
import re
import subprocess
import sys

from .instagram import InstagramClient, InstagramPublishError


def _emit(level: str, message: str) -> None:
    if os.getenv("GITHUB_ACTIONS") == "true":
        print(f"::{level}::{message}")
    else:
        print(message)


def _gh(*args: str, body: str | None = None) -> bool:
    """Pass credentials only via stdin, suppress subprocess outputs and exceptions."""
    try:
        result = subprocess.run(
            ["gh", *args], input=body, text=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=60, check=False,
        )
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def refresh_local(repo: str, token: str, user_id: str) -> int:
    """Explicit local operation only: refresh token then replace repo secret via gh."""
    if os.getenv("GITHUB_ACTIONS") == "true" or not sys.stdin.isatty():
        _emit("error", "Refresh is only supported in an interactive terminal, not GitHub Actions.")
        return 1
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        _emit("error", "Supply a repository in owner/name format.")
        return 1
    if not _gh("auth", "status", "--hostname", "github.com"):
        _emit("error", "Authenticate GitHub CLI first using gh auth login.")
        return 1
    if not _gh("secret", "list", "--repo", repo):
        _emit("error", "GitHub CLI cannot access the repository's secrets. No refresh attempted.")
        return 1
    print("This refreshes the current valid, at least 24-hour-old Instagram token and replaces")
    print("the repository secret INSTAGRAM_ACCESS_TOKEN, then updates its expiry variable.")
    print("If GitHub rejects the write, you may need to generate a new token in Meta.")
    if input(f"Type {repo} to approve the refresh and repository secret update: ").strip() != repo:
        print("Cancelled. No token refreshed.")
        return 1
    token = token or getpass.getpass("Current long-lived Instagram token: ")
    user_id = user_id or getpass.getpass("Instagram user ID: ")
    client = InstagramClient(token, user_id)
    renewed = client.refresh_long_lived()
    # Check the returned credential against the intended account before installing it.
    checked = InstagramClient(renewed.token, user_id).check_health(renewed.expires_at.isoformat())
    if not checked.valid:
        _emit("error", "Refreshed token could not be validated. Regenerate it in the Meta dashboard.")
        return 1
    if not _gh("secret", "set", "INSTAGRAM_ACCESS_TOKEN", "--repo", repo, body=renewed.token):
        _emit("error", "GitHub did not confirm the secret replacement. Regenerate a token and update the secret manually.")
        return 1
    expiry = renewed.expires_at.isoformat(timespec="seconds")
    if not _gh("variable", "set", "INSTAGRAM_TOKEN_EXPIRES_AT", "--repo", repo, body=expiry):
        _emit("error", f"Token saved, but expiry variable not confirmed. Set INSTAGRAM_TOKEN_EXPIRES_AT to {expiry} manually.")
        return 1
    print(f"Refreshed token saved securely in GitHub. Recorded expiry: {expiry}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check Instagram token; never print credentials.")
    parser.add_argument("--refresh", action="store_true", help="Explicit interactive long-lived token refresh and GitHub secret update.")
    parser.add_argument("--repo", help="GitHub repository (owner/name) for --refresh.")
    args = parser.parse_args(argv)
    token = os.getenv("INSTAGRAM_ACCESS_TOKEN", "")
    user = os.getenv("INSTAGRAM_USER_ID", "")
    try:
        if args.refresh:
            if not args.repo:
                parser.error("--refresh requires --repo")
            return refresh_local(args.repo, token, user)
        health = InstagramClient(token, user).check_health()
        if not health.valid:
            _emit("error", health.message)
            return 1
        if health.severity in {"urgent", "warning"}:
            # Failed daily check triggers standard GitHub Actions failure notifications.
            # Scheduled publication uses .valid instead, so near expiry won't block it.
            _emit("warning", health.message)
            return 1
        if health.severity == "unknown":
            _emit("warning", health.message)
            return 1
        _emit("notice", health.message)
        return 0
    except InstagramPublishError as exc:
        _emit("error", str(exc))
        return 1
    except (EOFError, KeyboardInterrupt):
        _emit("error", "Token operation cancelled.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
