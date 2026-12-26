"""Render the existing Canva artwork into ordered Instagram-ready carousels."""

from __future__ import annotations

import hashlib
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageChops, ImageDraw, ImageFont

from .menu_parser import MenuDay, WeeklyMenu

ROOT = Path(__file__).resolve().parents[1]
BACKGROUNDS = ROOT / "assets" / "backgrounds"
FONTS = ROOT / "assets" / "fonts"
ILLUSTRATIONS = ROOT / "assets" / "illustrations"
GENERATED = ROOT / "generated"

GREEN = (39, 112, 66)
ORANGE = (196, 96, 34)
LUNCH_BACKGROUND = (216, 235, 250)
LUNCH_NAVY = (24, 72, 133)
LUNCH_TEXT = (34, 69, 112)
CANVA_CREAM = (255, 246, 234)
SIZE = (1080, 1350)
KINDS = {"lunch", "nutrition"}

# Retain the existing fact bank and stable date-based selection.
FOOD_WASTE_FACTS = [
    "About 24% of the waste sent to U.S. landfills is food.",
    "About 60% of U.S. wasted food from homes, stores, and food service was landfilled in 2019.",
    "The U.S. generated about 66 million tons of wasted food in 2019.",
    "Food waste causes about 58% of methane emissions escaping from U.S. landfills.",
    "Landfilled food waste produced about 55 million metric tons of CO2-equivalent emissions in 2020.",
    "Food waste makes up about 24% of landfill waste but causes about 58% of landfill methane emissions.",
    "The climate impact of U.S. landfilled food waste in 2020 was comparable to the yearly emissions of about 15 coal-fired power plants.",
    "The climate impact of U.S. landfilled food waste in 2020 was comparable to the yearly energy use of about 7 million homes.",
]

HEADER_BOXES = {
    "monday": {"weekday": (90, 65, 590, 225), "date": (610, 65, 970, 225)},
    "tuesday": {"weekday": (90, 65, 610, 225), "date": (630, 65, 970, 225)},
    "wednesday": {"weekday": (90, 65, 650, 225), "date": (665, 65, 970, 225)},
    "thursday": {"weekday": (90, 65, 635, 225), "date": (650, 65, 970, 225)},
    "friday": {"weekday": (90, 65, 500, 225), "date": (520, 65, 970, 225)},
}


class RenderError(RuntimeError):
    """A poster cannot be safely generated with all intended information."""


@lru_cache(maxsize=128)
def _font(size: int) -> ImageFont.FreeTypeFont:
    for path in (
        "DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            pass
    raise RenderError("DejaVu Sans Bold is missing; install the documented font package.")


@lru_cache(maxsize=128)
def _display_font(size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(FONTS / "Chewy-Regular.ttf", size)
    except OSError:
        raise RenderError("Required Chewy-Regular.ttf is missing or invalid.") from None


def _box(draw, text, font):
    return draw.textbbox((0, 0), text, font=font)


def _width(draw, text, font):
    left, _, right, _ = _box(draw, text, font)
    return right - left


def _height(draw, text, font):
    _, top, _, bottom = _box(draw, text, font)
    return bottom - top


def _fit_font(draw, text, max_width, start, minimum=24, font_loader=_font, max_height=None):
    for size in range(start, minimum - 1, -1):
        font = font_loader(size)
        if _width(draw, text, font) <= max_width and (
            max_height is None or _height(draw, text, font) <= max_height
        ):
            return font
    raise RenderError("A poster heading is too long to fit.")


def _place(draw, text, x, y, font, fill):
    """Draw by the actual visible glyph top-left, rather than its baseline."""
    left, top, _, _ = _box(draw, text, font)
    draw.text((x - left, y - top), text, font=font, fill=fill)


def _center(draw, text, box, font, fill):
    x0, y0, x1, y1 = box
    w, h = _width(draw, text, font), _height(draw, text, font)
    if w > x1 - x0 or h > y1 - y0:
        raise RenderError("Centered text exceeds its reserved box.")
    _place(draw, text, x0 + (x1 - x0 - w) // 2, y0 + (y1 - y0 - h) // 2, font, fill)


def _split_word(draw, word, font, width):
    chunks = []
    chunk = ""
    for ch in word:
        if chunk and _width(draw, chunk + ch, font) > width:
            chunks.append(chunk)
            chunk = ""
        chunk += ch
        if _width(draw, chunk, font) > width:
            raise RenderError("An individual glyph exceeds the reserved box.")
    if chunk:
        chunks.append(chunk)
    return chunks


def _wrap(draw, text, font, width):
    """Wrap lines, including unusually long unbroken words."""
    lines = []
    line = ""
    for word in text.split():
        if _width(draw, word, font) > width:
            if line:
                lines.append(line)
                line = ""
            chunks = _split_word(draw, word, font, width)
            lines.extend(chunks[:-1])
            line = chunks[-1]
            continue
        trial = f"{line} {word}" if line else word
        if not line or _width(draw, trial, font) <= width:
            line = trial
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def _line_height(draw, text, font):
    return max(font.size + 5, _height(draw, text, font) + 3)


def _category_order(categories: dict[str, list[str]], kind="lunch"):
    preferred = (
        ["Lunch Entree", "Vegetables", "Fruit"]
        if kind == "lunch"
        else ["Breakfast Entree", "Nutrition Entree", "Fruit", "Vegetables", "Grains", "Milk"]
    )
    visible = {
        key: value for key, value in categories.items()
        if key.strip().casefold() not in {"condiment", "condiments"} and value
    }
    priority = {key.casefold(): i for i, key in enumerate(preferred)}
    return sorted(visible.items(), key=lambda pair: priority.get(pair[0].casefold(), len(priority)))


def _menu_layout(draw, categories, width, available_height, kind="lunch"):
    """Measure and fit exactly the same text that will be drawn.

    Layout entries are (text, x-offset, y-offset, font).  The full original
    text is retained; if it cannot fit, stop rather than crop or omit food.
    """
    # Nutrition menus have fewer options; enlarge them to use the poster.
    # Keep the lunch typography compact for its larger number of options.
    for item_size in range(46 if kind == "nutrition" else 27, 17, -1):
        heading = _font(item_size + 10)
        font = _font(item_size)
        indent = max(24, item_size + 3)
        line_gap = max(2, item_size // 4)
        category_gap = max(5, item_size // 2)
        heading_gap = 7
        if kind == "nutrition" and item_size > 27:
            line_gap = max(10, item_size // 3)
            category_gap = max(24, item_size)
            heading_gap = 15
        rows = []
        y = 0
        for category, items in categories:
            for line in _wrap(draw, category.upper(), heading, width):
                rows.append((line, 0, y, heading))
                y += _line_height(draw, line, heading)
            y += heading_gap
            for item in items:
                lines = _wrap(draw, item, font, width - indent - 20)
                if not lines:
                    raise RenderError("An empty menu item cannot be displayed.")
                for index, line in enumerate(lines):
                    if index == 0:
                        rows.append(("•", 20, y, font))
                    rows.append((line, 20 + indent, y, font))
                    y += _line_height(draw, line, font)
                y += line_gap
            y += category_gap
        if y <= available_height:
            return rows
    raise RenderError("A day's menu exceeds the poster's readable area; no items were dropped.")


def _weekly_food_fact(menu: WeeklyMenu):
    digest = hashlib.sha256(menu.monday.isoformat().encode("utf-8")).digest()
    return FOOD_WASTE_FACTS[int.from_bytes(digest[:4], "big") % len(FOOD_WASTE_FACTS)]


def _blue_background(image: Image.Image) -> Image.Image:
    """Tint only cream-like pixels, feathering illustration edges."""
    diff = ImageChops.difference(image, Image.new("RGB", image.size, CANVA_CREAM))
    red, green, blue = diff.split()
    distance = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    mask = distance.point([255 if n <= 5 else max(0, round(255 * (40 - n) / 35))
                           for n in range(256)])
    tint = Image.new("RGB", image.size, LUNCH_BACKGROUND)
    return Image.composite(tint, image, mask)


# Keep the original Canva assets unchanged for breakfast. All weekday fruit
# artwork is identical, so clean sections of Monday/Thursday provide an exact
# caterpillar-free reference for lunch, including fruit edges.
# Placements stay outside the typography and menu-content rectangles.
# Each entry is (left, top, box width, box height, counterclockwise angle).
# Fixed per-day poses make repeated exports deterministic.
BUTTERFLY_PLACEMENTS = {
    "cover": [(255, 5, 175, 125, 12), (535, 825, 215, 190, -18)],
    "monday": [(175, 1221, 205, 128, -23)],
    "tuesday": [(785, 760, 195, 185, 28)],
    "wednesday": [(790, 263, 210, 190, -36)],
    "thursday": [(810, 630, 205, 185, 48)],
    "friday": [(835, 452, 210, 185, -12)],
}


def _theme(kind: str):
    return (LUNCH_NAVY, LUNCH_TEXT) if kind == "lunch" else (GREEN, ORANGE)


def _read_background(name: str):
    try:
        with Image.open(BACKGROUNDS / f"{name}.png") as source:
            image = source.convert("RGB")
    except (OSError, ValueError):
        raise RenderError(f"Required {name} background is missing or invalid.") from None
    if image.size != SIZE:
        raise RenderError(f"Expected a 1080 x 1350 {name} background.")
    return image


def _clean_lunch_background(name: str):
    if name != "cover":
        image = _read_background("monday")
        # Monday's only caterpillar is in the lower left; Thursday is
        # identical in that region but has its caterpillar at the top.
        image.paste(_read_background("thursday").crop((0, 1200, 720, 1350)), (0, 1200))
        return image

    image = _read_background("cover")
    draw = ImageDraw.Draw(image)
    draw.rectangle((277, 60, 435, 165), fill=CANVA_CREAM)
    # Remove the little caterpillar clinging to the grill leg; preserve the
    # straight leg by matching its linen-like green color and sloping edges.
    draw.rectangle((605, 863, 694, 949), fill=CANVA_CREAM)
    leg_color = image.getpixel((685, 850))
    draw.polygon([(673, 863), (692, 863), (677, 949), (657, 949)], fill=leg_color)
    return image


@lru_cache(maxsize=1)
def _butterfly():
    try:
        with Image.open(ILLUSTRATIONS / "lunch-butterfly.png") as source:
            image = source.convert("RGBA")
            alpha = image.getchannel("A")
            # Trim transparent padding before proportional placement.
            bounds = alpha.point(lambda n: 255 if n > 12 else 0).getbbox()
            if not bounds:
                raise ValueError("Empty butterfly image")
            return image.crop(bounds)
    except (OSError, ValueError):
        raise RenderError("Required lunch-butterfly.png is missing or invalid.") from None


@lru_cache(maxsize=16)
def _butterfly_pose(width: int, height: int, angle: int):
    # Rotate the RGBA illustration before fitting it into its reserved box.
    # Expanding the canvas avoids cropping wingtips at larger angles.
    sticker = _butterfly().rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)
    bounds = sticker.getchannel("A").getbbox()
    if bounds is None:
        raise RenderError("Butterfly artwork is empty.")
    sticker = sticker.crop(bounds)
    sticker.thumbnail((width, height), Image.Resampling.LANCZOS)
    return sticker


def _open_background(name: str, kind="lunch"):
    if kind == "nutrition":
        return _read_background(name)
    image = _blue_background(_clean_lunch_background(name))
    for x, y, width, height, angle in BUTTERFLY_PLACEMENTS[name]:
        if x < 0 or y < 0 or x + width > image.width or y + height > image.height:
            raise RenderError("Butterfly artwork exceeds the poster.")
        sticker = _butterfly_pose(width, height, angle)
        image.paste(sticker, (x + (width - sticker.width) // 2,
                              y + (height - sticker.height) // 2), sticker)
    return image


def _save(image, path: Path):
    image.save(path, "JPEG", quality=94)
    return path


def _draw_paragraph(draw, text, box, start, minimum, fill, centered=False):
    x0, y0, x1, y1 = box
    for size in range(start, minimum - 1, -1):
        font = _font(size)
        lines = _wrap(draw, text, font, x1 - x0)
        heights = [_line_height(draw, line, font) for line in lines]
        if sum(heights) <= y1 - y0:
            y = y0
            for line, height in zip(lines, heights):
                x = x0 + ((x1 - x0 - _width(draw, line, font)) // 2 if centered else 0)
                _place(draw, line, x, y, font, fill)
                y += height
            return
    raise RenderError("A paragraph exceeds the poster's readable area.")


def render_cover(menu: WeeklyMenu, kind="lunch", output_dir=None):
    if kind not in KINDS:
        raise RenderError("Unknown menu kind.")
    output_dir = Path(output_dir) if output_dir is not None else GENERATED / kind / menu.monday.isoformat()
    output_dir.mkdir(parents=True, exist_ok=True)
    image = _open_background("cover", kind)
    primary, accent = _theme(kind)
    draw = ImageDraw.Draw(image)

    # Keep the approved lunch title; distinguish the breakfast carousel.
    title = "GAWHS MENU" if kind == "lunch" else "BREAKFAST / NUTRITION"
    date_label = f"{menu.monday:%m/%d} - {menu.days[-1].day:%m/%d}"
    title_font = _fit_font(draw, title, 850, 120, 54, _display_font, max_height=145)
    _center(draw, title, (115, 130, 965, 285), title_font, primary)
    date_font = _fit_font(draw, date_label, 600, 66, 42)
    _center(draw, date_label, (240, 295, 840, 375), date_font, primary)

    heading = "DID YOU KNOW?"
    heading_font = _fit_font(draw, heading, 500, 48, 34)
    _center(draw, heading, (290, 1050, 790, 1120), heading_font, accent)
    fact = _weekly_food_fact(menu)
    # The old cover used a compact fact. Keep it inside the same lower panel.
    _draw_paragraph(draw, fact, (130, 1125, 950, 1310), 30, 24, accent, centered=True)
    return _save(image, output_dir / "01-cover.jpg")


def render_day(day: MenuDay, index: int, kind="lunch", output_dir=None):
    if kind not in KINDS:
        raise RenderError("Unknown menu kind.")
    output_dir = Path(output_dir) if output_dir is not None else GENERATED / kind / (day.day - timedelta(days=day.day.weekday())).isoformat()
    output_dir.mkdir(parents=True, exist_ok=True)
    day_name = day.day.strftime("%A").lower()
    if day_name not in HEADER_BOXES:
        raise RenderError("Only Monday through Friday can be rendered.")
    image = _open_background(day_name, kind)
    primary, accent = _theme(kind)
    draw = ImageDraw.Draw(image)

    weekday_text = day_name.upper()
    date_text = f"{day.day:%m/%d}"
    boxes = HEADER_BOXES[day_name]
    weekday_box, date_box = boxes["weekday"], boxes["date"]
    weekday_font = _fit_font(draw, weekday_text, weekday_box[2] - weekday_box[0] - 20,
                            110, 54, _display_font, max_height=150)
    date_font = _fit_font(draw, date_text, date_box[2] - date_box[0] - 20,
                         104, 54, max_height=150)
    _center(draw, weekday_text, weekday_box, weekday_font, primary)
    _center(draw, date_text, date_box, date_font, primary)

    start_y = 275
    if kind == "nutrition":
        label = "BREAKFAST / NUTRITION MENU"
        label_font = _fit_font(draw, label, 760, 32, 22)
        _place(draw, label, 105, 240, label_font, primary)
        start_y = 310

    max_y = 1220 if day_name == "monday" else 1285
    if kind == "nutrition" and day_name == "monday":
        max_y = 1170  # Leave the lower caterpillar untouched.
    if day.no_school:
        note = (day.note or "No school").strip().upper()
        if "NO SCHOOL" not in note:
            note = f"NO SCHOOL — {note}"
        if kind == "nutrition":
            _draw_paragraph(draw, note, (105, 475, 775, max_y), 78, 32, accent)
        else:
            _draw_paragraph(draw, note, (105, max(start_y, 300), 805, max_y), 52, 28, accent)
    elif not day.categories:
        # Preview may be run directly; automatic publication must validate first.
        _draw_paragraph(draw, "MENU NOT PUBLISHED YET", (105, max(start_y, 300), 805, max_y),
                        38, 28, accent)
    else:
        categories = _category_order(day.categories, kind)
        if not categories:
            raise RenderError("No displayable menu items remain after category filtering.")
        for text, x, y, font in _menu_layout(draw, categories, 670, max_y - start_y, kind):
            _place(draw, text, 105 + x, start_y + y, font, accent)

    return _save(image, output_dir / f"{index:02d}-{day_name}.jpg")


def render_week(menu: WeeklyMenu, kind="lunch", output_dir=None) -> list[Path]:
    """Render exactly six slides in cover, Mon–Fri order to an isolated folder."""
    if kind not in KINDS:
        raise RenderError("Unknown menu kind.")
    if menu.monday.weekday() != 0 or [day.day for day in menu.days] != [
        menu.monday + timedelta(days=i) for i in range(5)
    ]:
        raise RenderError("Expected exactly five ordered weekdays starting on Monday.")
    output_dir = Path(output_dir) if output_dir is not None else GENERATED / kind / menu.monday.isoformat()
    output_dir.mkdir(parents=True, exist_ok=True)
    # Do not expose a half-rendered carousel if any slide fails.
    with TemporaryDirectory(prefix=".render-", dir=output_dir) as temporary:
        work = Path(temporary)
        paths = [render_cover(menu, kind, work)]
        paths.extend(render_day(day, i, kind, work) for i, day in enumerate(menu.days, 2))
        final = []
        for path in paths:
            target = output_dir / path.name
            path.replace(target)
            final.append(target)
    return final
