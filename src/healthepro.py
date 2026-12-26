"""Read-only client for Health-e Pro's public menu API."""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Iterable

import requests

LOG = logging.getLogger(__name__)
BASE = "https://menus.healthepro.com/api"


class HealthEProError(RuntimeError):
    """Safe-to-log upstream or verification error (never contains source IDs/URL)."""


@dataclass(frozen=True)
class HealthEProConfig:
    organization_id: int
    site_id: int
    menu_id: int


@dataclass(frozen=True)
class MenuMetadata:
    label: str
    meal_type: int
    published_months: frozenset[tuple[int, int]]


def _unwrap(payload: Any) -> Any:
    return payload.get("data", payload) if isinstance(payload, dict) else payload


class HealthEProClient:
    def __init__(self, config: HealthEProConfig, timeout: int = 30) -> None:
        self.config = config
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "weekly-menu-bot/2.0", "Accept": "application/json"})

    def _get_json(self, url: str, operation: str = "menu data") -> Any:
        # Retry only transient failures. Never log endpoint, raw body or request
        # exception, since they can expose private configuration and identifiers.
        for attempt in range(3):
            try:
                response = self.session.get(url, timeout=self.timeout)
                status = response.status_code
                if status == 200:
                    try:
                        return response.json()
                    except ValueError:
                        raise HealthEProError(f"Invalid JSON from Health-e Pro ({operation})") from None
                if status not in (408, 429, 500, 502, 503, 504):
                    raise HealthEProError(f"Health-e Pro returned HTTP {status} ({operation})")
            except requests.RequestException:
                status = None
            if attempt < 2:
                LOG.warning("Retrying Health-e Pro %s (attempt %s/3)", operation, attempt + 2)
                time.sleep(2**attempt)
        raise HealthEProError(f"Health-e Pro unavailable ({operation}; HTTP {status or 'unavailable'})")

    @property
    def _menu_url(self) -> str:
        return f"{BASE}/organizations/{self.config.organization_id}/menus/{self.config.menu_id}"

    def verify_menu(self, kind: str, allow_breakfast_as_nutrition: bool = False) -> MenuMetadata:
        if kind not in {"lunch", "nutrition"}:
            raise ValueError("Unknown menu kind")
        listing = _unwrap(self._get_json(
            f"{BASE}/organizations/{self.config.organization_id}/sites/{self.config.site_id}/menus/",
            "site menu list",
        ))
        if not isinstance(listing, list):
            raise HealthEProError("Unexpected site menu list response")
        matches = [m for m in listing if isinstance(m, dict) and str(m.get("id")) == str(self.config.menu_id)]
        if len(matches) != 1:
            raise HealthEProError("Configured menu was not uniquely found at the configured site")
        meta = _unwrap(self._get_json(self._menu_url, "menu metadata"))
        if not isinstance(meta, dict) or str(meta.get("id")) != str(self.config.menu_id):
            raise HealthEProError("Unexpected or mismatched menu metadata")
        try:
            meal_type = int(meta["meal_type_id"])
            listed_type = int(matches[0]["meal_type_id"])
            week_size = int(meta["days_in_week"])
            first_weekday = int(meta["first_day_of_week"])
        except (KeyError, ValueError, TypeError):
            raise HealthEProError("Incomplete menu metadata") from None
        if meal_type != listed_type or week_size != 5 or first_weekday != 1:
            raise HealthEProError("Unexpected or conflicting meal type or week structure")
        label = str(meta.get("public_name") or meta.get("name") or "").strip()
        listed_label = str(matches[0].get("public_name") or matches[0].get("name") or "").strip()
        if not label or label.casefold() != listed_label.casefold():
            raise HealthEProError("Missing or mismatched menu name")
        lname = label.casefold()
        if kind == "lunch" and (meal_type != 2 or "lunch" not in lname):
            raise HealthEProError("Lunch configuration does not match an upstream Lunch menu")
        if kind == "nutrition":
            if meal_type == 1 and "breakfast" in lname:
                if not allow_breakfast_as_nutrition:
                    raise HealthEProError(
                        "Configured nutrition menu is labeled Breakfast upstream. Confirm it serves your nutrition break "
                        "before enabling ALLOW_BREAKFAST_AS_NUTRITION."
                    )
            elif not any(term in lname for term in ("nutrition", "snack")) or any(
                term in lname for term in ("lunch", "supper", "dinner")
            ):
                raise HealthEProError("Configured nutrition menu is not labeled Nutrition or Snack")
        months = meta.get("published_months")
        if not isinstance(months, list):
            raise HealthEProError("Published-month list missing from Health-e Pro")
        try:
            published = [date.fromisoformat(x) for x in months]
        except (TypeError, ValueError):
            raise HealthEProError("Invalid published-month list from Health-e Pro") from None
        if any(d.day != 1 for d in published):
            raise HealthEProError("Invalid published-month date from Health-e Pro")
        return MenuMetadata(label, meal_type, frozenset((d.year, d.month) for d in published))

    def date_overwrites(self, year: int, month: int) -> list[dict[str, Any]]:
        url = f"{self._menu_url}/year/{year}/month/{month}/date_overwrites"
        data = _unwrap(self._get_json(url, "date overwrites"))
        if not isinstance(data, list) or not all(isinstance(x, dict) for x in data):
            raise HealthEProError("Unexpected date-overwrites response")
        return data

    def recipes(self, start_date: date, end_date: date) -> Any:
        url = f"{self._menu_url}/start_date/{start_date.isoformat()}/end_date/{end_date.isoformat()}/recipes/"
        data = _unwrap(self._get_json(url, "recipes"))
        if not isinstance(data, list) or not all(isinstance(x, dict) for x in data):
            raise HealthEProError("Unexpected recipes response")
        return data

    def fetch_week(self, monday: date, kind: str = "lunch", allow_breakfast_as_nutrition: bool = False):
        """Verify correct menu, then fetch all target dates, splitting month boundaries.

        Refuse unpublished months, even if some positive rows are returned. A missing
        row in a published month remains unknown—not an inferred school closure.
        Recipes are fetched only if a recipe ID lacks a display name; all-closed
        and fully named weeks need no recipe lookup.
        """
        from .menu_parser import parse_week

        if monday.weekday() != 0:
            raise ValueError("Target week must start on a Monday")
        meta = self.verify_menu(kind, allow_breakfast_as_nutrition)
        dates = [monday + timedelta(days=i) for i in range(5)]
        groups: dict[tuple[int, int], list[date]] = {}
        for d in dates:
            groups.setdefault((d.year, d.month), []).append(d)
        if not set(groups).issubset(meta.published_months):
            raise HealthEProError("Target week includes a month not published by Health-e Pro")
        rows: list[dict[str, Any]] = []
        for y, m in groups:
            rows.extend(self.date_overwrites(y, m))
        # Preserve the first-party display name; query recipes only for ID fallback.
        # Fetch each month independently because a range spanning two months may
        # be rejected by Health-e Pro.
        menu = parse_week(monday, rows, [])
        if any(d.unresolved for d in menu.days):
            recipes: list[dict[str, Any]] = []
            for days in groups.values():
                recipes.extend(self.recipes(days[0], days[-1]))
            menu = parse_week(monday, rows, recipes)
        return menu


def decode_setting(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            decoded = json.loads(value)
            if isinstance(decoded, dict):
                return decoded
        except json.JSONDecodeError:
            pass
    return {}


def iter_dicts(value: Any) -> Iterable[dict[str, Any]]:
    """Retained compatibility helper; never used to index nested ingredient IDs."""
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from iter_dicts(child)
    elif isinstance(value, list):
        for child in value:
            yield from iter_dicts(child)
