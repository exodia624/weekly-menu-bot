import os
import unittest
from datetime import date
from unittest.mock import patch
from src.main import target_monday, summer_blocked, main


class MainTests(unittest.TestCase):
    def test_target_week(self):
        self.assertEqual(target_monday(date(2026,11,8), ""), date(2026,11,9))
        self.assertEqual(target_monday(date(2026,11,9), ""), date(2026,11,9))
        self.assertEqual(target_monday(date(2026,12,31), ""), date(2027,1,4))
        with self.assertRaises(ValueError):
            target_monday(date(2026,11,8), "2026-11-10")

    @patch.dict(os.environ, {"SUMMER_START":"06-15","SUMMER_END":"08-09","DISABLE_SUMMER_BLACKOUT":"false"})
    def test_summer(self):
        self.assertTrue(summer_blocked(date(2027,6,14)))
        self.assertTrue(summer_blocked(date(2027,7,5)))
        self.assertTrue(summer_blocked(date(2027,8,9)))
        self.assertFalse(summer_blocked(date(2027,8,16)))
        self.assertFalse(summer_blocked(date(2027,12,20)))

    @patch.dict(os.environ, {"DRY_RUN":"true","MENU_KIND":"both","WEEK_START":"2026-11-09"})
    @patch("src.main.run_kind", side_effect=[RuntimeError("first failure"), "preview generated"])
    def test_independent_menus(self, run):
        self.assertEqual(main(),1)
        self.assertEqual([i.args[0] for i in run.call_args_list], ["lunch","nutrition"])

    @patch.dict(os.environ, {"DRY_RUN":"false","GITHUB_ACTIONS":"false"})
    @patch("src.main.run_kind")
    def test_local_publish_denied(self, run):
        self.assertEqual(main(),1)
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
