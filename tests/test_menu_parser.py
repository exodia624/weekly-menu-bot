import json
import unittest
from datetime import date, timedelta
from unittest.mock import Mock

from src.healthepro import HealthEProClient, HealthEProConfig, HealthEProError
from src.menu_parser import parse_week, recipe_name_index, validate_week

MONDAY = date(2026, 11, 9)


def rows_for(monday=MONDAY, category="Lunch Entree"):
    return [
        {
            "day": (monday + timedelta(days=i)).isoformat(),
            "setting": json.dumps({"current_display": [
                {"type": "category", "name": category},
                {"type": "recipe", "name": "Sample entree"},
            ]}),
        }
        for i in range(5)
    ]


def closure(row, label="No school"):
    return {**row, "setting": json.dumps({"days_off": {"status": 1, "description": label}})}


def verify_fixture(label, meal_type, months=None):
    return {"id": 3, "public_name": label, "meal_type_id": meal_type,
            "days_in_week": 5, "first_day_of_week": 1,
            "published_months": months or ["2026-11-01"]}


class ParserTests(unittest.TestCase):
    def test_recipe_index_uses_root_recipes_not_nested_allergens(self):
        payload = {"data": [
            {"id": 10, "name": "Pizza"},
            {"recipe_id": 20, "recipe_name": "Carrots", "allergens": [{"id": 10, "name": "Milk"}]},
        ]}
        self.assertEqual(recipe_name_index(payload), {"10": "Pizza", "20": "Carrots"})

    def test_resolves_id_fallback_and_keeps_first_party_names(self):
        rows = rows_for()
        rows[0]["setting"] = json.dumps({"current_display": [
            {"type": "category", "name": "Lunch Entree"},
            {"item": 10}, {"item": 20, "name": "Shown name"},
            {"type": "text", "name": "or"},
        ]})
        payload = [{"id": 10, "name": "Pizza"}, {"id": 20, "name": "Different raw name"}]
        menu = parse_week(MONDAY, rows, payload)
        self.assertEqual(menu.days[0].categories["Lunch Entree"], ["Pizza", "Shown name"])
        self.assertEqual(validate_week(menu).status, "ready")

    def test_completely_closed_week(self):
        rows = [closure(row) for row in rows_for()]
        self.assertEqual(validate_week(parse_week(MONDAY, rows, [])).status, "closed")

    def test_one_explicit_holiday_allowed(self):
        rows = rows_for()
        rows[2] = closure(rows[2], "Veterans Day")
        menu = parse_week(MONDAY, rows, [])
        self.assertEqual(menu.days[2].note, "Veterans Day")
        self.assertTrue(validate_week(menu).ready)

    def test_missing_row_never_means_holiday(self):
        menu = parse_week(MONDAY, rows_for()[:-1], [])
        self.assertFalse(menu.days[-1].no_school)
        self.assertEqual(validate_week(menu).status, "incomplete")

    def test_holiday_only_partial_week_is_incomplete(self):
        self.assertEqual(validate_week(parse_week(MONDAY, [closure(rows_for()[0])], [])).status, "incomplete")

    def test_duplicate_rows_are_ambiguous(self):
        rows = rows_for()
        self.assertEqual(validate_week(parse_week(MONDAY, rows + [rows[0]], [])).status, "incomplete")

    def test_unresolved_recipe_blocks_even_if_other_items_present(self):
        rows = rows_for()
        rows[0]["setting"] = json.dumps({"current_display": [
            {"type": "category", "name": "Lunch Entree"},
            {"type": "recipe", "name": "Pizza"},
            {"type": "recipe", "item": 99},
        ]})
        self.assertEqual(validate_week(parse_week(MONDAY, rows, [])).status, "incomplete")

    def test_breakfast_and_lunch_validate_independently(self):
        breakfast = parse_week(MONDAY, rows_for(category="Breakfast Entree"), [])
        lunch = parse_week(MONDAY, rows_for(), [])
        self.assertTrue(validate_week(breakfast, "nutrition").ready)
        self.assertTrue(validate_week(lunch, "lunch").ready)
        self.assertEqual(validate_week(breakfast, "lunch").status, "incomplete")

    def test_side_only_data_does_not_publish(self):
        menu = parse_week(MONDAY, rows_for(category="Condiments"), [])
        self.assertEqual(validate_week(menu).status, "incomplete")

    def test_bad_current_setting_never_uses_old_setting(self):
        rows = rows_for()
        rows[0]["setting_original"] = rows[0]["setting"]
        rows[0]["setting"] = "{oops"
        self.assertEqual(validate_week(parse_week(MONDAY, rows, [])).status, "incomplete")


class ClientTests(unittest.TestCase):
    def client(self):
        return HealthEProClient(HealthEProConfig(1, 2, 3))

    def test_reject_breakfast_alias_without_opt_in(self):
        c = self.client()
        meta = verify_fixture("Breakfast", 1)
        c._get_json = Mock(side_effect=[{"data": [meta]}, {"data": meta}])
        with self.assertRaisesRegex(HealthEProError, "Breakfast"):
            c.verify_menu("nutrition")

    def test_breakfast_alias_opt_in(self):
        c = self.client()
        meta = verify_fixture("Breakfast", 1)
        c._get_json = Mock(side_effect=[{"data": [meta]}, {"data": meta}])
        self.assertEqual(c.verify_menu("nutrition", True).meal_type, 1)

    def test_lunch_does_not_use_breakfast_menu(self):
        c = self.client()
        meta = verify_fixture("Breakfast", 1)
        c._get_json = Mock(side_effect=[{"data": [meta]}, {"data": meta}])
        with self.assertRaises(HealthEProError):
            c.verify_menu("lunch")

    def test_wrong_site_rejected(self):
        c = self.client()
        c._get_json = Mock(return_value={"data": []})
        with self.assertRaisesRegex(HealthEProError, "site"):
            c.verify_menu("lunch")

    def test_cross_month_unpublished_fails_before_data_fetch(self):
        c = self.client()
        meta = verify_fixture("Lunch", 2)
        c._get_json = Mock(side_effect=[{"data": [meta]}, {"data": meta}])
        with self.assertRaisesRegex(HealthEProError, "not published"):
            c.fetch_week(date(2026, 11, 30))
        self.assertEqual(c._get_json.call_count, 2)

    def test_cross_month_split_requests(self):
        c = self.client()
        monday = date(2026, 11, 30)
        rows = rows_for(monday)
        meta = verify_fixture("Lunch", 2, ["2026-11-01", "2026-12-01"])
        c._get_json = Mock(side_effect=[{"data": [meta]}, {"data": meta}, {"data": rows[:1]}, {"data": rows[1:]}])
        self.assertTrue(validate_week(c.fetch_week(monday)).ready)
        self.assertIn("/month/11/", c._get_json.call_args_list[2].args[0])
        self.assertIn("/month/12/", c._get_json.call_args_list[3].args[0])

    def test_http_400_not_silently_empty(self):
        c = self.client()
        response = Mock(status_code=400)
        c.session.get = Mock(return_value=response)
        with self.assertRaisesRegex(HealthEProError, "HTTP 400"):
            c.date_overwrites(2026, 12)

    def test_secret_endpoint_not_in_error(self):
        c = self.client()
        response = Mock(status_code=403)
        c.session.get = Mock(return_value=response)
        with self.assertRaises(HealthEProError) as ctx:
            c.date_overwrites(2026, 12)
        self.assertNotIn("https://", str(ctx.exception))
        self.assertNotIn("/organizations/", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
