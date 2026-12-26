# Weekly Menu Bot v2.0

An automated Python system that retrieves my school's weekly lunch and breakfast/nutrition menus from Health-e Pro, organizes the data, and turns it into Instagram-ready JPGs. I originally made this as part of my community service group's project to reduce food waste on campus. By having the menu available before lunch, students can decide which line to go into instead of getting food they don't want and throwing it away.

## What changed in v2

- Two independently validated menus, with separate six-image carousels: cover, Monday, Tuesday, Wednesday, Thursday, Friday.
- The original Canva lunch graphics and Chewy font are preserved. Nutrition uses the same art, with a distinct Breakfast / Nutrition heading. Condiments are excluded and the cover has a rotating, week-stable food-waste fact.
- A Sunday evening publishing schedule, a second Sunday attempt, and a Monday morning retry (Los Angeles time, including daylight saving time).
- A missing or incomplete menu is not treated as a holiday. Only explicitly confirmed closure days are labeled no school. A fully closed week does not post.
- Conservative configurable summer blackout, duplicate-post journal, verified public JPG URLs, and Meta container readiness polling.
- Daily token checks, advance renewal warnings, a GitHub issue alert, and an optional interactive supported long-lived token refresh.

## How it works

```text
Health-e Pro -> validate each menu -> render 6 JPGs -> preview artifact
                                                    |
                               enabled + valid + not already posted
                                                    |
                                   push immutable JPGs to GitHub
                                                    |
                                  prepare Instagram carousel
                                                    |
                                 push pending publication state
                                                    |
                                 publish once -> mark posted
```

The menu source is read-only. IDs are supplied as secrets rather than embedded in Python or the documentation. Both posts use the same professional Instagram account by default.

## Quick setup (existing repo)

1. Open your repository in GitHub Codespaces. Download and unzip the v2 ZIP, then copy its **contents (including hidden files)** into the repository root, replacing existing files with the same paths. You do not need to delete the repo or re-upload the art separately. The old workflow must be replaced, not kept alongside this one. See `SETUP.md` for commands.
2. Settings → Secrets and variables → Actions → **Secrets**. Keep the existing secrets and add the new nutrition menu ID:

   | Secret name | Purpose |
   |---|---|
   | `HEP_ORG_ID` | Health-e Pro organization |
   | `HEP_SITE_ID` | Health-e Pro site |
   | `HEP_MENU_ID` | Lunch menu ID |
   | `HEP_SNACK_MENU_ID` | Breakfast/nutrition menu ID |
   | `INSTAGRAM_ACCESS_TOKEN` | Instagram Login access token |
   | `INSTAGRAM_USER_ID` | Instagram professional account ID |

3. In **Variables**, add the settings below. Start with `AUTOPUBLISH=false`. The nutrition menu provided for this project is officially labeled **HS Breakfast** upstream; the site has no independent Nutrition/Snack entry. Preview it first and check that it really serves your nutrition break. If yes, set `ALLOW_BREAKFAST_AS_NUTRITION=true`. If not, set `ENABLE_NUTRITION=false` until you have the correct ID. The bot will not silently relabel an unconfirmed breakfast menu as nutrition.
4. Enable GitHub Actions and ensure the workflow can write contents on the default branch. Enable Issues for token alerts if desired. In GitHub notification settings enable Actions email or web notifications for failed runs.
5. Actions → **Weekly Menu Bot v2** → Run workflow. Leave **Publish** unchecked. Use a Monday with published menus to review both carousel previews (download the artifact). Actions → **Instagram Token Health** → Run workflow to verify the same account and publishing access.
6. Only once the previews and token check are correct, set `AUTOPUBLISH=true`. On a Sunday or Monday you can manually test **Publish** checked for the current week; otherwise wait for the schedule. Scheduled runs now publish without manual approval. To pause scheduled live posting, set `AUTOPUBLISH=false`.

### Repository variables

| Variable | Default | Purpose |
|---|---|---|
| `AUTOPUBLISH` | false | Opt in to scheduled live posting |
| `ENABLE_NUTRITION` | true | Enable nutrition generation |
| `ALLOW_BREAKFAST_AS_NUTRITION` | false | Confirm breakfast feed is the one served during nutrition |
| `INSTAGRAM_TOKEN_EXPIRES_AT` | blank | Actual recorded expiration, ISO date or timezone-aware timestamp; required for advance warnings |
| `INSTAGRAM_API_VERSION` | v23.0 | Existing Meta API version; change only after checking compatibility |
| `SUMMER_START` | 06-15 | Recurring inclusive summer blackout start (MM-DD) |
| `SUMMER_END` | 08-09 | Recurring inclusive summer blackout end (MM-DD) |
| `DISABLE_SUMMER_BLACKOUT` | false | Disable recurring summer protection only if appropriate |

These summer dates are conservative defaults, **not a verified school calendar**. Update each year as needed. Any overlap with a weekday blocks live publishing for that week. Previewing is still possible. No separate school calendar is assumed.

## Schedule and validation

All times are local to Los Angeles:

| When | What happens |
|---|---|
| Sunday 6:10 PM | Generate and, if enabled, publish next week's carousels |
| Sunday 9:10 PM | Retry failed or newly published menus |
| Monday 6:10 AM | Final scheduled retry for the same week |
| Every day 9:17 AM | Check token validity, account match, publishing scope and recorded expiry |

Each menu is checked independently. The source menu must belong to the configured site, match its requested meal type, cover all target months, and have valid data or an explicit closure for each weekday. One valid menu can publish even if the other is unavailable. Both menus use one account. Missing, unpublished, malformed, side-only or partially populated weeks are withheld and reported as failures so they can retry. A fully confirmed closed week is a normal skip. A week spanning months waits until both months are published.

GitHub schedules are best effort. Delays and skipped runs are possible, and a public repository may have scheduled workflows disabled after 60 days of inactivity. Check Actions when school resumes after a long break. The default branch is checked out fresh at every run. Live posting is restricted to the current target week on Sunday or Monday; manual preview can select any Monday.

## Instagram credentials and token renewal

Use the Instagram API with **Instagram Login**, with a professional account and the permissions `instagram_business_basic` and `instagram_business_content_publish`. Use the account ID and token from the existing Meta app. No Instagram password, Facebook login password or username needs to be stored in this project.

- Open [Meta for Developers](https://developers.facebook.com/apps/) and select your existing app. Go to the Instagram API setup / API setup with Instagram Login area and generate or renew the access token for the same authorized account. Confirm the account ID and permissions.
- Replace `INSTAGRAM_ACCESS_TOKEN` in GitHub Actions Secrets. Record the real expiry in the `INSTAGRAM_TOKEN_EXPIRES_AT` variable rather than assuming a date.
- Run **Instagram Token Health** manually. It checks the API even if the expiry variable is stale. Meta OAuth code 190 is recognized as an expired/revoked/invalid token, and authentication/permission problems produce sanitized errors.
- At 14 days or less (and again at 7 days or less), the health workflow deliberately reports a warning/failure. It also alerts when expiry is unknown or invalid. This does not prevent publishing while the token still validates. The daily workflow creates one generic open issue; after recovery it closes that issue. GitHub Actions failure notifications must be enabled in your account preferences.
- Optional refresh: Meta supports refreshing an unexpired long-lived Instagram Login token after it is at least 24 hours old. From an authenticated interactive local or Codespaces terminal, install requirements, sign in to GitHub CLI, then run:

  ```bash
  python -m src.token_health --refresh --repo OWNER/REPO
  ```

  The command asks you to confirm the target repo and enter hidden credentials, checks the current account, refreshes through the official endpoint, verifies the renewed token and updates the GitHub secret through stdin plus the expiry variable. This is not an unattended Actions refresh: the built-in Actions token lacks repository secret-write authority and giving a public bot a powerful PAT just to rotate credentials would increase risk. Expired/revoked tokens must be reauthorized in Meta. This interactive refresh path has offline tests, but must be verified with real credentials by the account owner.

## Duplicate protection and recovery

`state/lunch/YYYY-MM-DD.json` and `state/nutrition/YYYY-MM-DD.json` are durable, separate publication records. They are pushed to the default branch before the one Instagram publish call. GitHub concurrency serializes runs. A completed record skips later retries, and a pending record blocks new posts until Meta confirms that its exact container is already published. The bot does not blindly repeat an ambiguous request.

If a run says a previous publication is unresolved:

1. Look at the target account in Instagram for that exact menu and week.
2. If the post exists, leave the journal intact and retry the workflow; if Meta no longer exposes the container but you confirmed the post, change the record to `"status": "posted"` and remove only the `container_id` field.
3. If the post definitely does not exist and Meta confirms the pending container failed/expired, remove that record in a commit and retry **only** after verifying it cannot appear later.
4. If you cannot establish what happened, leave it pending. Doing nothing is safer than creating a duplicate.

This protects v2 workflow posts, not manually created Instagram posts or v1 history. If you already posted a particular menu/week manually, seed the matching record with `{"kind":"lunch","week":"YYYY-MM-DD","status":"posted"}` (or nutrition) before enabling live posting for it. Never delete posted records or run a different publishing script in parallel. A branch write error blocks the live publish call; branch protection may require permitting the Actions bot to write or adapting the journal storage.

## Local preview and testing

Use Python 3.12 and DejaVu Sans Bold (on Ubuntu/Debian: `sudo apt-get install fonts-dejavu-core`). In a local terminal, provide the Health-e Pro secret values as environment variables or source a **private** local `.env` file. The example file contains no actual credentials. Do not publish from your terminal.

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
DRY_RUN=true WEEK_START=2026-11-09 MENU_KIND=both python -m src.main
```

Artifacts are under `previews/lunch/` and `previews/nutrition/`. Generated source images go under `generated/v2/<menu>/<Monday>/`. Successful publishing writes only the six public JPGs and journal records to GitHub; the menu JSON is a local file or Actions artifact (artifacts may be accessible to signed-in users on a public repository). Do not put confidential information into graphics, captions or menu data.

## Project structure

```text
.github/workflows/
  weekly-menu.yml        # Scheduled generation, preview and publishing
  token-health.yml       # Daily token checks and one alert issue
assets/
  backgrounds/          # Original blank Canva slide backgrounds
  fonts/                # Chewy-Regular.ttf and its original LICENSE.txt
  source/               # Original Canva graphics
src/
  healthepro.py          # Verified Health-e Pro API retrieval
  menu_parser.py         # Parsing and independent validation
  renderer.py            # Instagram carousel renderer
  instagram.py           # Instagram Login API client
  token_health.py        # Token health / interactive renewal
  state.py               # Durable journal and public image hosting
  main.py                # Local-time orchestration
state/                   # Per-menu/week publication journal (created on demand)
tests/                   # Offline parser, renderer, token and journal tests
generated/               # Generated images and menu data
previews/                # Downloadable preview outputs
```

## Font and artwork

The original Canva backgrounds are unchanged. Chewy is included with its original Apache 2.0 license at [assets/fonts/LICENSE.txt](assets/fonts/LICENSE.txt). DejaVu Sans is used as a system font/fallback. No separate Canva font files are included.

## Costs, privacy and limitations

The bot needs no Buffer, paid hosting service or Canva API subscription. GitHub-hosted standard Actions runners are generally free for public repositories, subject to GitHub limits. Meta's API account/app access and permissions remain subject to Meta requirements.

The Instagram token, school IDs and account ID should remain in Actions Secrets. The repository itself is public so Meta can download JPGs from immutable raw GitHub URLs. The original artwork identifies the school and earlier commits may contain IDs; replacing the current files does not erase Git history. Public posts, public assets and any public issue text remain public. Never expose an access token in commits, logs, screenshots, issues or chat; rotate any credentials previously shared.

Health-e Pro is an unofficial integration with a public web API and can change. No live Instagram publish was performed during development. The first real run needs to be verified by the owner. Sources and documentation:
- [GitHub Actions scheduling and timezone syntax](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#onschedule)
- [GitHub workflow notifications](https://docs.github.com/en/actions/concepts/workflows-and-actions/notifications-for-workflow-runs)
- [Instagram Login](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login/business-login)
- [Instagram content publishing](https://developers.facebook.com/documentation/instagram-platform/content-publishing)
