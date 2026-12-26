"""Durable at-most-once publication journal and immutable public image hosting."""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path
from datetime import date

import requests


class StateError(RuntimeError):
    pass


class GitJournal:
    def __init__(self, root: Path, repository: str, branch: str):
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
            raise StateError("Invalid GitHub repository setting.")
        if not branch or branch.startswith("-"):
            raise StateError("Missing or invalid default branch.")
        self.root, self.repository, self.branch = root.resolve(), repository, branch

    def git(self, *args: str) -> str:
        p = subprocess.run(["git", *args], cwd=self.root, text=True, capture_output=True)
        if p.returncode:
            # Git can include remote credentials or local paths in errors.
            raise StateError("Git journal operation failed; check repository write access and branch protection.")
        return p.stdout.strip()

    def assert_current(self) -> None:
        self.git("fetch", "origin", self.branch)
        if self.git("rev-parse", "HEAD") != self.git("rev-parse", "FETCH_HEAD"):
            raise StateError("Remote changed. Rerun from the latest default branch; no publication attempted.")

    def path(self, kind: str, monday: date) -> Path:
        if kind not in ("lunch", "nutrition") or monday.weekday() != 0:
            raise StateError("Invalid journal key.")
        return self.root / "state" / kind / f"{monday.isoformat()}.json"

    def read(self, kind: str, monday: date) -> dict | None:
        p = self.path(kind, monday)
        if not p.exists():
            return None
        try:
            record = json.loads(p.read_text())
            if (record["kind"] != kind or record["week"] != monday.isoformat()
                    or record["status"] not in ("pending", "posted")
                    or (record["status"] == "pending" and not str(record.get("container_id", "")).isdigit())):
                raise ValueError
            return record
        except (ValueError, KeyError, TypeError):
            raise StateError("Invalid publication journal. Inspect it before proceeding.") from None

    def commit(self, paths: list[Path], message: str) -> str:
        self.assert_current()
        rel = [str(p.resolve().relative_to(self.root)) for p in paths]
        self.git("add", "-f", "--", *rel)
        # Do not commit any unrelated staged changes.
        staged = self.git("diff", "--cached", "--name-only").splitlines()
        if set(staged) - set(rel):
            raise StateError("Unexpected staged files; refusing to commit.")
        if staged:
            self.git("commit", "-m", message, "--", *rel)
            self.git("push", "origin", f"HEAD:refs/heads/{self.branch}")
        self.assert_current()
        return self.git("rev-parse", "HEAD")

    def write(self, kind: str, monday: date, status: str, container_id: str) -> None:
        if status not in ("pending", "posted") or not str(container_id).isdigit():
            raise StateError("Invalid publication transition.")
        previous = self.read(kind, monday)
        if status == "pending" and previous is not None:
            raise StateError("Publication already reserved.")
        if status == "posted" and (not previous or previous["status"] != "pending"
                                   or previous["container_id"] != container_id):
            raise StateError("Publication was not reserved.")
        path = self.path(kind, monday)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Container ID is an opaque media-creation identifier, not the token/account ID.
        data = {"kind": kind, "week": monday.isoformat(), "status": status}
        if status == "pending":
            data["container_id"] = container_id
        path.write_text(json.dumps(data, indent=2) + "\n")
        self.commit([path], f"Menu bot: {kind} {monday} {status}")

    def public_urls(self, paths: list[Path]) -> list[str]:
        ref = self.commit(paths, "Menu bot: publish-ready carousel images")
        urls = [f"https://raw.githubusercontent.com/{self.repository}/{ref}/{p.resolve().relative_to(self.root).as_posix()}"
                for p in paths]
        # Verify public bytes are exactly those approved locally, not an HTML login page.
        for path, url in zip(paths, urls):
            for attempt in range(5):
                try:
                    response = requests.get(url, timeout=20)
                    if response.status_code == 200 and response.content == path.read_bytes():
                        break
                except requests.RequestException:
                    pass
                if attempt < 4:
                    time.sleep(5)
            else:
                raise StateError("A carousel image is not publicly reachable or differs from the generated file.")
        return urls


def publish_once(journal: GitJournal, instagram, kind: str, monday: date, paths: list[Path], caption: str) -> str:
    """The reservation is pushed before the sole publish request.

    If a publish request or final journal push fails, don't assume it failed remotely.
    The next run checks the same container, never creates another for that week.
    """
    journal.assert_current()
    record = journal.read(kind, monday)
    if record:
        if record["status"] == "posted":
            return "already posted"
        container = record["container_id"]
        if instagram.container_status(container) == "PUBLISHED":
            journal.write(kind, monday, "posted", container)
            return "reconciled published"
        raise StateError("A prior publication is unresolved; inspect Instagram and the journal before retrying.")
    urls = journal.public_urls(paths)
    container = instagram.create_carousel(urls, caption)
    journal.write(kind, monday, "pending", container)
    # Never retry this mutation blindly, even if the client times out.
    instagram.publish(container)
    journal.write(kind, monday, "posted", container)
    return "published"
