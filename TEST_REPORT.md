# v2.0 verification report

Source: current default branch snapshot of the existing weekly-menu-bot
repository, tree `6c1ff451a5d0e1ba3ec25ba5eda31f65a29e27e0`. Retrieved
all 35 files plus directory tree through read-only GitHub API; binary and
text source bytes were checked against Git blob hashes. Existing background
PNGs, source PNGs, font and license are unchanged in this overlay.

## Live read-only checks

- Site menu list: supplied nutrition ID is publicly labeled **2026–27 HS
  Breakfast**, meal type 1; no separate Nutrition/Snack listing was found.
- November 9–13, 2026: both lunch and breakfast/nutrition generated six
  JPGs each in the correct order. Veterans Day was explicitly marked closed.
- December 7–11: lunch validated ready, breakfast/nutrition refused because
  December is not listed as published.
- December 21–25: lunch verified as explicitly closed for winter recess.
- December 28–January 1: blocked because January was unpublished.
- Reviewed contact sheets for the rendered lunch and breakfast layouts.
  All original background images decode; Chewy font and license remain intact.

## Automated checks

49 offline unit tests passed, covering:
- parser, source verification, month boundaries, holiday/unknown distinction,
  substantive entree validation and breakfast alias opt-in (19)
- poster fit, category exclusion, distinct headings and order (5)
- Instagram account identity, publishing scope, quota, expiry handling,
  refresh operation, sanitized failures, ordered containers and publish safety (18)
- target dates, summer blackout, independent menus, local live-post denial (4)
- durable journal in real temporary local Git remotes, duplicate suppression,
  pending reconciliation, failed reservation push (3)

Both workflow YAMLs parsed successfully and schedule timezone syntax was
checked against GitHub's official docs. Tests ran with system Python and
installed requests/Pillow; the workflow installation pins the repo's own
requirements for deployment.

## Not performed

No changes to the live repository, no write requests to Instagram, no access
to the user's GitHub Secrets and no actual token refresh. API authorization,
public raw-image reachability from Meta, GitHub branch rules and live GitHub
Actions execution must be verified during installation. The pending journal
intentionally requires manual reconciliation when Meta cannot establish
whether it published. GitHub scheduling and notification delivery are best
effort. The default summer blackout is an assumption, not a school calendar.
