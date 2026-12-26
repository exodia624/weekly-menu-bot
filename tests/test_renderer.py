from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image, ImageDraw

from src.menu_parser import MenuDay, WeeklyMenu
from src.renderer import (
    FOOD_WASTE_FACTS, RenderError, _category_order, _font, _weekly_food_fact,
    _width, _wrap, render_week, _open_background, _theme, _menu_layout,
    CANVA_CREAM, LUNCH_BACKGROUND, GREEN, ORANGE, LUNCH_NAVY, LUNCH_TEXT,
    _read_background, _clean_lunch_background, BUTTERFLY_PLACEMENTS, _butterfly, _butterfly_pose,
)


def sample_week():
    monday = date(2026, 11, 9)
    categories = {
        "Lunch Entree": [
            "HLP Chicken Bowl",
            "Grilled Cheese Sandwich (2 MMA/2WG)",
            "Pepperoni Pizza",
            "Vegetarian Pizza",
            "Spicy Chicken Lavash Wrap",
            "PB & J Combo",
            "Kick'n Veggie Salad w/ Dinner Roll",
            "Protein Grab-n-Go",
        ],
        "Vegetables": ["Seasonal Vegetables - 1/2 Cup", "Sub Salad"],
        "Fruit": ["Seasonal Fruit Variety", "Juice Variety 4oz"],
        "Grains": ["Artisan Dinner Roll"],
        "Milk": ["1% White Milk, 8oz", "Fat Free Chocolate Milk"],
        "Condiments": ["Hot Sauce Packet", "Italian Dressing"],
    }
    return WeeklyMenu(monday, [
        MenuDay(monday + timedelta(days=i), no_school=True, note="No school")
        if i == 2 else MenuDay(monday + timedelta(days=i), categories=categories.copy())
        for i in range(5)
    ])


class RendererTests(unittest.TestCase):
    def test_carousels_are_separate_ordered_and_valid(self):
        expected_names = [
            "01-cover.jpg", "02-monday.jpg", "03-tuesday.jpg",
            "04-wednesday.jpg", "05-thursday.jpg", "06-friday.jpg",
        ]
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            lunch = render_week(sample_week(), "lunch", root / "lunch")
            nutrition = render_week(sample_week(), "nutrition", root / "nutrition")
            self.assertEqual(expected_names, [p.name for p in lunch])
            self.assertEqual(expected_names, [p.name for p in nutrition])
            self.assertEqual(12, len(set(lunch + nutrition)))
            for path in lunch + nutrition:
                with Image.open(path) as image:
                    image.load()
                    self.assertEqual(image.size, (1080, 1350))
                    self.assertEqual(image.format, "JPEG")
                    self.assertEqual(image.mode, "RGB")
                self.assertLess(path.stat().st_size, 8 * 1024 * 1024)
            self.assertNotEqual(lunch[0].read_bytes(), nutrition[0].read_bytes())
            self.assertNotEqual(lunch[1].read_bytes(), nutrition[1].read_bytes())
            # Equivalent reruns render identical slides, including the cover fact.
            cover = lunch[0].read_bytes()
            refreshed = render_week(sample_week(), "lunch", root / "lunch")
            self.assertEqual(cover, refreshed[0].read_bytes())

    def test_breakfast_preserves_original_caterpillar_art(self):
        for name in BUTTERFLY_PLACEMENTS:
            original = _read_background(name)
            breakfast = _open_background(name, "nutrition")
            lunch = _open_background(name, "lunch")
            self.assertEqual(original.tobytes(), breakfast.tobytes())
            self.assertEqual(breakfast.getpixel((0, 0)), CANVA_CREAM)
            self.assertEqual(lunch.getpixel((0, 0)), LUNCH_BACKGROUND)
        self.assertEqual(_theme("nutrition"), (GREEN, ORANGE))
        self.assertEqual(_theme("lunch"), (LUNCH_NAVY, LUNCH_TEXT))

    def test_clean_weekday_backdrops_are_identical(self):
        original = _clean_lunch_background("monday")
        for name in ("tuesday", "wednesday", "thursday", "friday"):
            self.assertEqual(original.tobytes(), _clean_lunch_background(name).tobytes())

    def test_butterfly_placements_fit(self):
        sticker = _butterfly()
        self.assertEqual(sticker.mode, "RGBA")
        for name, placements in BUTTERFLY_PLACEMENTS.items():
            for x, y, w, h, angle in placements:
                pose = _butterfly_pose(w, h, angle)
                self.assertLessEqual(pose.width, w)
                self.assertLessEqual(pose.height, h)
                self.assertLessEqual(x + w, 1080)
                self.assertLessEqual(y + h, 1350)
                self.assertTrue(name == "cover" or y >= 1220 or x >= 775)

    def test_each_weekday_uses_a_different_butterfly_pose(self):
        angles = [BUTTERFLY_PLACEMENTS[day][0][-1] for day in
                  ("monday", "tuesday", "wednesday", "thursday", "friday")]
        self.assertEqual(len(set(angles)), 5)
        self.assertTrue(any(a < 0 for a in angles) and any(a > 0 for a in angles))
        self.assertNotEqual(_butterfly_pose(180, 180, -30).tobytes(),
                            _butterfly_pose(180, 180, 30).tobytes())

    def test_short_nutrition_menu_uses_larger_readable_type(self):
        draw = ImageDraw.Draw(Image.new("RGB", (1080, 1350)))
        categories = [("Breakfast Entree", ["Cereal", "Parfait"]),
                      ("Fruit", ["Apple"]), ("Milk", ["Chocolate Milk"])]
        compact = _menu_layout(draw, categories, 670, 860, "lunch")
        expanded = _menu_layout(draw, categories, 670, 860, "nutrition")
        self.assertGreater(max(row[3].size for row in expanded), max(row[3].size for row in compact))
        self.assertGreater(max(row[2] for row in expanded), max(row[2] for row in compact))
        self.assertTrue(all(row[1] + _width(draw, row[0], row[3]) <= 670 for row in expanded))

    def test_dense_nutrition_menu_stays_in_bounds(self):
        draw = ImageDraw.Draw(Image.new("RGB", (1080, 1350)))
        categories = [("Breakfast Entree", ["Breakfast Burrito with Egg and Cheese"] * 6),
                      ("Fruit", ["Seasonal Fruit Variety", "Fresh Apple"]),
                      ("Milk", ["Fat Free Chocolate Milk", "White Milk"])]
        rows = _menu_layout(draw, categories, 670, 860, "nutrition")
        self.assertTrue(all(row[1] + _width(draw, row[0], row[3]) <= 670 for row in rows))
        self.assertTrue(all(row[2] + row[3].size + 5 <= 860 for row in rows))

    def test_condiments_are_hidden_and_fact_stable(self):
        menu = sample_week()
        self.assertNotIn("Condiments", dict(_category_order(menu.days[0].categories)))
        self.assertNotIn(" Condiment ", dict(_category_order({" Condiment ": ["x"]})))
        self.assertEqual(_weekly_food_fact(menu), _weekly_food_fact(sample_week()))
        self.assertIn(_weekly_food_fact(menu), FOOD_WASTE_FACTS)

    def test_long_unbroken_item_wraps_without_dropping_characters(self):
        draw = ImageDraw.Draw(Image.new("RGB", (1080, 1350)))
        font = _font(27)
        word = "ABCDEFGHIJKLMNOPQRSTUVWXYZ" * 4
        lines = _wrap(draw, word, font, 150)
        self.assertGreater(len(lines), 1)
        self.assertEqual("".join(lines), word)
        self.assertTrue(all(_width(draw, line, font) <= 150 for line in lines))

    def test_oversized_menu_refuses_to_produce_partial_carousel(self):
        menu = sample_week()
        menu.days[-1].categories = {"Entrees": ["Item " + str(i) for i in range(150)]}
        with TemporaryDirectory() as temporary:
            output = Path(temporary) / "lunch"
            with self.assertRaises(RenderError):
                render_week(menu, "lunch", output)
            self.assertEqual(list(output.glob("*.jpg")), [])

    def test_wrong_week_order_refuses_to_render(self):
        menu = sample_week()
        menu.days.reverse()
        with TemporaryDirectory() as temporary, self.assertRaises(RenderError):
            render_week(menu, "lunch", temporary)


if __name__ == "__main__":
    unittest.main()
