import json
import subprocess
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch

from src.state import GitJournal, StateError, publish_once


class TestJournal(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.root = base / "repo"
        self.remote = base / "remote.git"
        subprocess.run(["git", "init", "--bare", str(self.remote)], check=True, capture_output=True)
        self.root.mkdir()
        self.git("init", "-b", "main")
        self.git("config", "user.name", "test")
        self.git("config", "user.email", "test@example.invalid")
        self.git("commit", "--allow-empty", "-m", "initial")
        self.git("remote", "add", "origin", str(self.remote))
        self.git("push", "-u", "origin", "main")
        self.j = GitJournal(self.root, "example/repo", "main")
        self.monday = date(2026, 11, 9)
        self.ig = Mock()
        self.ig.create_carousel.return_value = "123456"
        self.ig.publish.return_value = "789"

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True, text=True).stdout

    def test_durable_success_and_duplicate(self):
        with patch.object(self.j, "public_urls", return_value=["url"]):
            self.assertEqual(publish_once(self.j, self.ig, "lunch", self.monday, [], "caption"), "published")
            self.assertEqual(publish_once(self.j, self.ig, "lunch", self.monday, [], "caption"), "already posted")
        self.assertEqual(self.ig.publish.call_count, 1)
        self.assertEqual(self.j.read("lunch", self.monday)["status"], "posted")
        self.assertIsNone(self.j.read("nutrition", self.monday))
        self.assertIn('"posted"', self.git("show", "origin/main:state/lunch/2026-11-09.json"))

    def test_lost_response_reconciled_without_second_publish(self):
        self.ig.publish.side_effect = TimeoutError()
        with patch.object(self.j, "public_urls", return_value=["url"]):
            with self.assertRaises(TimeoutError):
                publish_once(self.j, self.ig, "lunch", self.monday, [], "caption")
            self.ig.container_status.return_value = "FINISHED"
            with self.assertRaises(StateError):
                publish_once(self.j, self.ig, "lunch", self.monday, [], "caption")
            self.ig.container_status.return_value = "PUBLISHED"
            self.assertEqual(publish_once(self.j, self.ig, "lunch", self.monday, [], "caption"), "reconciled published")
        self.assertEqual(self.ig.publish.call_count, 1)

    def test_failed_pending_push_never_publishes(self):
        with patch.object(self.j, "public_urls", return_value=["url"]), patch.object(self.j, "write", side_effect=StateError("push failed")):
            with self.assertRaises(StateError):
                publish_once(self.j, self.ig, "lunch", self.monday, [], "caption")
        self.ig.publish.assert_not_called()


if __name__ == "__main__":
    unittest.main()
