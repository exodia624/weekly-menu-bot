# Upgrade installation — existing repository

This is an overlay, not a new repository. Nothing was pushed or published when
this package was created. Keep your existing Git history, secrets, and assets.

## 1. Install the files

1. Download the ZIP and open the existing GitHub repository in Codespaces
   (**Code → Codespaces → Create codespace** or open your existing one).
2. In the Codespaces Explorer, upload the ZIP into the repository root. You
   can drag the single ZIP file (including on macOS). If the web Explorer
   upload is unavailable, use your existing local git checkout instead.
3. In the terminal at the root of the existing repo:

   ```bash
   git status
   unzip -l weekly-menu-bot-v2.0.zip
   unzip -o weekly-menu-bot-v2.0.zip
   rm weekly-menu-bot-v2.0.zip
   git status
   git diff --stat
   ```

   The ZIP has the actual repo files at its root, including `.github`.
   If any pre-existing uncommitted work appears before unzipping, save or
   commit it first. Do not discard your work or delete the repo.

4. Confirm the workflow file is `.github/workflows/weekly-menu.yml`, not
   a nested folder. If you have any other legacy workflow that can publish
   Instagram posts, disable it before activating v2. The original
   weekly-menu.yml is replaced by this package.
5. Test, then push:

   ```bash
   python -m pip install -r requirements.txt
   python -m unittest discover -s tests -v
   git add README.md SETUP.md TEST_REPORT.md .env.example .gitignore .github src tests state assets requirements.txt
   git status
   git diff --cached --stat
   git commit -m "Upgrade weekly menu bot to v2.0"
   git push origin main
   ```

   Review the staged diff for secrets before the commit. Use the repo's
   default branch if it is not main. GitHub may show no changes to assets
   because exact originals are included. Do not upload `.env`.

## 2. Set secrets and variables

On GitHub, navigate to **Settings → Secrets and variables → Actions**.
Keep the existing five secrets from v1. Add `HEP_SNACK_MENU_ID` with the
nutrition/breakfast menu ID you supplied. See the README for all names.

Switch to the **Variables** tab. Add:
- `AUTOPUBLISH` = `false`
- `ENABLE_NUTRITION` = `true`
- `ALLOW_BREAKFAST_AS_NUTRITION` = `false` initially
- `INSTAGRAM_TOKEN_EXPIRES_AT` = actual expiry date/time from your token

The verified nutrition ID is officially **HS Breakfast**, not Snack.
Only change `ALLOW_BREAKFAST_AS_NUTRITION` to `true` if this is indeed the
food served during your nutrition period. Otherwise set
`ENABLE_NUTRITION=false` until the correct menu is available.

Check Actions is enabled under Settings → Actions → General. The publishing
workflow requests contents write permission; branch rules must allow the bot
to push the JPGs and state records. Enable Issues under Settings → General
for the deduplicated token issue alert.

## 3. Run safely

Actions → **Weekly Menu Bot v2** → Run workflow. For a working historical
preview choose 2026-11-09 and both, leave publish unchecked.
Download the weekly-menu-previews artifact. Review the order, labels, and menu.
This historic run will never publish.

Actions → **Instagram Token Health** → Run workflow. If it fails, open the log,
renew credentials or set their expiry as instructed in the README.

When everything is correct, set `AUTOPUBLISH=true`. The next Sunday at
6:10 PM Los Angeles time will be the first automatic attempt (with retries at
9:10 PM and Monday 6:10 AM). If you already manually posted that week's menu,
seed the matching posted state first as described in README.

**Do not create a new Meta app or Buffer account if the existing professional
Instagram account and app work.** To pause posting, set
`AUTOPUBLISH=false`; this still permits manual preview and token checks.

## 4. Notifications

On GitHub open your profile → Settings → Notifications. Enable Actions
notifications, preferably email/web for failures. Scheduled workflow
notifications go to the user who owns/last changed the schedule; watch the
repository or subscribe to the token alert issue if needed.
Check the Actions page on returning from a long school break.

## 5. Renew the token

Follow README's Meta renewal steps. Never paste a token into a public file or
issue. Use the optional interactive refresh command only while the current
long-lived token is still valid. The automatic check runs daily even during
school breaks, but cannot silently replace the GitHub secret on its own.
