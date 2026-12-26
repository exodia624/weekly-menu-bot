"""Weekly orchestration. Preview by default; publish only in the trusted workflow."""
from __future__ import annotations

import json
import logging
import os
import shutil
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .healthepro import HealthEProClient, HealthEProConfig
from .instagram import InstagramClient
from .menu_parser import WeeklyMenu, validate_week
from .renderer import RenderError, render_week
from .state import GitJournal, publish_once

ROOT = Path(__file__).resolve().parents[1]
LA = ZoneInfo("America/Los_Angeles")
LOG = logging.getLogger("weekly-menu")
KINDS = ("lunch", "nutrition")


def env_bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def target_monday(today: date | None = None, override: str | None = None) -> date:
    today = today or datetime.now(LA).date()
    override = os.getenv("WEEK_START", "") if override is None else override
    if override.strip():
        result = date.fromisoformat(override)
        if result.weekday() != 0:
            raise ValueError("WEEK_START must be a Monday.")
        return result
    return today + timedelta(days=(7 - today.weekday()) % 7)


def summer_blocked(monday: date) -> bool:
    """Conservative recurring blackout. Any overlapping weekday blocks the week."""
    if env_bool("DISABLE_SUMMER_BLACKOUT"):
        return False
    start = os.getenv("SUMMER_START", "06-15")
    end = os.getenv("SUMMER_END", "08-09")
    bounds = [date.fromisoformat("2000-" + value).strftime("%m-%d") for value in (start, end)]
    if bounds[0] > bounds[1]:
        raise ValueError("SUMMER_START must precede SUMMER_END.")
    return any(bounds[0] <= (monday + timedelta(days=i)).strftime("%m-%d") <= bounds[1] for i in range(5))


def serialize(menu: WeeklyMenu, kind: str) -> dict:
    return {"kind": kind, "week_start": menu.monday.isoformat(), "days": [
        {"date": d.day.isoformat(), "no_school": d.no_school, "note": d.note,
         "categories": {k: v for k, v in d.categories.items() if k.strip().casefold() not in {"condiments", "condiment"}}}
        for d in menu.days]}


def caption(menu: WeeklyMenu, kind: str) -> str:
    prefix = "Weekly Lunch Menu" if kind == "lunch" else "Weekly Breakfast / Nutrition Menu"
    friday = menu.monday + timedelta(days=4)
    return f"{prefix} — {menu.monday:%B} {menu.monday.day}–{friday:%B} {friday.day}, {friday.year}"


def ensure_paths(paths: list[Path], output: Path) -> None:
    expected = ["01-cover.jpg", "02-monday.jpg", "03-tuesday.jpg", "04-wednesday.jpg",
                "05-thursday.jpg", "06-friday.jpg"]
    if [p.name for p in paths] != expected or not all(p.is_file() and p.parent == output for p in paths):
        raise RuntimeError("Incorrect carousel contents or order.")


def run_kind(kind: str, monday: date, *, publish: bool, journal=None) -> str:
    # An existing reservation wins over newly fetched or changed source data.
    ig = None
    if publish:
        journal.assert_current()
        previous = journal.read(kind, monday)
        if previous and previous["status"] == "posted":
            return "already posted"
        if previous:
            ig = InstagramClient(os.environ["INSTAGRAM_ACCESS_TOKEN"], os.environ["INSTAGRAM_USER_ID"])
            return publish_once(journal, ig, kind, monday, [], "")
    if publish and summer_blocked(monday):
        return "summer blackout: no post needed"
    if kind == "nutrition" and not env_bool("ENABLE_NUTRITION", True):
        return "disabled"
    config = HealthEProConfig(
        organization_id=int(os.environ["HEP_ORG_ID"]), site_id=int(os.environ["HEP_SITE_ID"]),
        menu_id=int(os.environ["HEP_MENU_ID" if kind == "lunch" else "HEP_SNACK_MENU_ID"]),
    )
    client = HealthEProClient(config)
    # Previewing breakfast is allowed and explicitly labeled. Live publication requires confirmation.
    confirmed = env_bool("ALLOW_BREAKFAST_AS_NUTRITION")
    menu = client.fetch_week(monday, kind=kind, allow_breakfast_as_nutrition=not publish or confirmed)
    validation = validate_week(menu, kind=kind)
    if validation.status == "closed":
        return "closed: no post needed"
    if validation.status != "ready":
        from .healthepro import HealthEProError
        raise HealthEProError(f"Menu incomplete: {validation.reason}; retry when verified.")
    output = ROOT / "generated" / "v2" / kind / monday.isoformat()
    output.mkdir(parents=True, exist_ok=True)
    paths = render_week(menu, kind=kind, output_dir=output)
    ensure_paths(paths, output)
    (output / "menu.json").write_text(json.dumps(serialize(menu, kind), indent=2) + "\n", encoding="utf-8")
    # Artifacts are separated from historical tracked generated images.
    preview = ROOT / "previews" / kind
    preview.mkdir(parents=True, exist_ok=True)
    for p in [*paths, output / "menu.json"]:
        shutil.copy2(p, preview / p.name)
    if not publish:
        return "preview generated"
    ig = InstagramClient(os.environ["INSTAGRAM_ACCESS_TOKEN"], os.environ["INSTAGRAM_USER_ID"])
    health = ig.check_health()
    if not health.valid:
        raise RuntimeError("Instagram token invalid; renew the credential in GitHub Secrets.")
    return publish_once(journal, ig, kind, monday, paths, caption(menu, kind))


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        today = datetime.now(LA).date()
        monday = target_monday(today)
        selected = os.getenv("MENU_KIND", "both")
        if selected not in ("both", *KINDS):
            raise ValueError("Invalid MENU_KIND.")
        publish = not env_bool("DRY_RUN", True)
        journal = None
        if publish:
            if os.getenv("GITHUB_ACTIONS") != "true":
                raise ValueError("Live publication is only allowed in the GitHub Actions workflow.")
            if monday != target_monday(today, "") or today.weekday() not in (6, 0):
                raise ValueError("Live publication is limited to Sunday/Monday for the current target week.")
            branch = os.environ["BOT_DEFAULT_BRANCH"]
            if os.getenv("GITHUB_REF") != f"refs/heads/{branch}":
                raise ValueError("Live publication is only allowed from the default branch.")
            journal = GitJournal(ROOT, os.environ["GITHUB_REPOSITORY"], branch)
    except Exception:
        LOG.error("Invalid workflow configuration or target week; no publication attempted.")
        return 1

    failed = False
    for kind in KINDS if selected == "both" else (selected,):
        try:
            LOG.info("%s: %s (%s)", kind, run_kind(kind, monday, publish=publish, journal=journal), monday)
        except Exception as exc:
            # Never print raw API exceptions, response bodies, or credential-bearing URLs.
            # Our custom API/state errors are sanitized; arbitrary exceptions are not.
            from .state import StateError
            from .healthepro import HealthEProError
            from .instagram import InstagramPublishError
            safe = isinstance(exc, (StateError, HealthEProError, InstagramPublishError, RenderError))
            msg = str(exc) if safe else ("Missing or invalid configuration, incomplete menu, rendering or token problem.")
            LOG.error("%s: %s [%s]", kind, msg, type(exc).__name__)
            failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
