"""Parse the public menu display, retaining completeness and closure signals."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from .healthepro import decode_setting


@dataclass
class MenuDay:
    day: date
    no_school: bool = False
    note: str | None = None
    categories: dict[str, list[str]] = field(default_factory=dict)
    source_present: bool = True
    unresolved: int = 0
    invalid: bool = False


@dataclass
class WeeklyMenu:
    monday: date
    days: list[MenuDay]


@dataclass(frozen=True)
class WeekValidation:
    status: str  # ready, closed, incomplete
    reason: str

    @property
    def ready(self) -> bool:
        return self.status == "ready"


def recipe_name_index(payload: Any) -> dict[str, str]:
    """Resolve recipe IDs only from actual top-level recipe records.

    Nested allergen/ingredient/attribute IDs must not overwrite recipe IDs.
    Ambiguous duplicate recipe IDs are deliberately excluded.
    """
    payload = payload.get("data", payload) if isinstance(payload, dict) else payload
    if isinstance(payload, dict):
        payload = payload.get("recipes", [])
    if not isinstance(payload, list):
        return {}
    values: dict[str, set[str]] = {}
    for obj in payload:
        if not isinstance(obj, dict):
            continue
        name = obj.get("display_name") or obj.get("recipe_name") or obj.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        for key in ("id", "recipe_id", "item_id"):
            val = obj.get(key)
            if val is not None:
                values.setdefault(str(val), set()).add(name.strip())
    return {key: next(iter(names)) for key, names in values.items() if len(names) == 1}


def _is_no_school(setting: dict[str, Any]) -> tuple[bool, str | None, bool]:
    days_off = setting.get("days_off", [])
    if isinstance(days_off, dict):
        days_off = [days_off]
    if not isinstance(days_off, list):
        return False, None, True
    notes: list[str] = []
    invalid = False
    for entry in days_off:
        if not isinstance(entry, dict):
            invalid = True
            continue
        # Only an explicit active status confirms no school.
        status = entry.get("status")
        if str(status).casefold() in ("1", "true"):
            notes.append(str(entry.get("description") or "No school").strip() or "No school")
        elif str(status).casefold() not in ("0", "false"):
            invalid = True
    return bool(notes), "; ".join(dict.fromkeys(notes)) or None, invalid


def _item_name(obj: dict[str, Any], recipes: dict[str, str]) -> str | None:
    for key in ("display_name", "recipe_name", "name"):
        val = obj.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    for key in ("item", "recipe_id", "item_id", "id"):
        value = obj.get(key)
        if value is not None and str(value) in recipes:
            return recipes[str(value)]
    return None


def _parse_display(setting: dict[str, Any], recipes: dict[str, str]):
    display = setting.get("current_display")
    if not isinstance(display, list):
        return {}, 0, True
    categories: dict[str, list[str]] = {}
    current = "Other"
    unresolved = 0
    invalid = False
    for entry in display:
        if not isinstance(entry, dict):
            invalid = True
            continue
        entry_type = str(entry.get("type", "")).casefold()
        if entry_type == "category":
            value = entry.get("name") or entry.get("item")
            if not isinstance(value, str) or not value.strip():
                invalid = True
                current = "Other"
            else:
                current = value.strip()
            continue
        if entry_type == "text":
            # Display connectors (Choice of, And, Or) are not foods.
            continue
        if entry_type not in ("recipe", ""):
            invalid = True
            continue
        name = _item_name(entry, recipes)
        if not name:
            unresolved += 1
        elif name not in categories.setdefault(current, []):
            categories[current].append(name)
    return categories, unresolved, invalid


def parse_current_display(setting: dict[str, Any], recipes: dict[str, str]) -> dict[str, list[str]]:
    return _parse_display(setting, recipes)[0]


def parse_week(monday: date, overwrite_rows: list[dict[str, Any]], recipes_payload: Any) -> WeeklyMenu:
    if monday.weekday() != 0:
        raise ValueError("Week must start on Monday")
    recipes = recipe_name_index(recipes_payload)
    by_day: dict[date, list[dict[str, Any]]] = {}
    for row in overwrite_rows:
        if not isinstance(row, dict):
            continue
        raw = row.get("day")
        if isinstance(raw, str):
            try:
                d = date.fromisoformat(raw[:10])
            except ValueError:
                continue
            by_day.setdefault(d, []).append(row)
    days = []
    for i in range(5):
        d = monday + timedelta(days=i)
        entries = by_day.get(d, [])
        if not entries:
            days.append(MenuDay(day=d, source_present=False))
            continue
        if len(entries) != 1:
            days.append(MenuDay(day=d, invalid=True))
            continue
        row = entries[0]
        # A malformed published setting must not fall back to potentially stale
        # setting_original. Original is used only if setting genuinely absent.
        setting = decode_setting(row.get("setting") if row.get("setting") is not None else row.get("setting_original"))
        if not setting:
            days.append(MenuDay(day=d, invalid=True))
            continue
        no_school, note, invalid = _is_no_school(setting)
        if no_school:
            # Explicit closure takes precedence over any inherited template recipes.
            # A malformed closure structure still blocks publication.
            days.append(MenuDay(d, True, note, invalid=invalid))
            continue
        categories, unresolved, bad_display = _parse_display(setting, recipes)
        days.append(MenuDay(d, categories=categories, unresolved=unresolved, invalid=invalid or bad_display))
    return WeeklyMenu(monday, days)


def _substantive(categories: dict[str, list[str]], kind: str) -> bool:
    """Require meal items, not just condiments/side listings or placeholders."""
    for name, values in categories.items():
        n = name.strip().casefold()
        if kind == "lunch":
            valid = (n.startswith("lunch") or "entree" in n or "entrée" in n or n == "main dish") and not any(x in n for x in ("breakfast", "snack", "nutrition", "supper", "dinner"))
        else:
            valid = any(x in n for x in ("breakfast", "snack", "nutrition", "entree", "entrée", "main dish")) and not any(x in n for x in ("lunch", "supper", "dinner"))
        if valid and any(isinstance(x, str) and x.strip() for x in values):
            return True
    return False


def validate_week(menu: WeeklyMenu, kind: str = "lunch") -> WeekValidation:
    """Independent fail-closed validation per menu; does not use another meal's dates."""
    if kind not in {"lunch", "nutrition"}:
        raise ValueError("Unknown menu kind")
    if menu.monday.weekday() != 0 or [d.day for d in menu.days] != [
        menu.monday + timedelta(days=i) for i in range(5)
    ]:
        return WeekValidation("incomplete", "Week does not contain exactly Monday through Friday")
    for d in menu.days:
        label = d.day.strftime("%A")
        if not d.source_present:
            return WeekValidation("incomplete", f"{label}: no published row")
        if d.invalid or d.unresolved:
            return WeekValidation("incomplete", f"{label}: malformed or unresolved data")
        if not d.no_school and not _substantive(d.categories, kind):
            return WeekValidation("incomplete", f"{label}: no substantive {kind} items")
    if all(d.no_school for d in menu.days):
        return WeekValidation("closed", "All five days explicitly marked closed")
    # A mix of active school days and explicit closures is safe to publish.
    return WeekValidation("ready", "Five resolved days with at least one service day")
