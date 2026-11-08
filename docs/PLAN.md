# Expense Tracker: build plan

## Context

The owner wants a personal income/expense web app, reachable over Tailscale and running 24/7 on the home server `thyme@192.168.1.10`. Inputs: manual entry, receipt photos read by Claude Haiku 5.5, receipt emails from 2 Gmail accounts, and phone notifications from allow-listed apps (Android). Duplicates are detected by transfer date + amount + transaction number.

The full design is in `docs/DESIGN.md`.

The project folder exists at `C:\Users\you\expense-tracker` (git init done, `docs/BRIEF.md`, `CLAUDE.md`, `.gitignore`). No code yet. The server has not been touched.

## Decisions confirmed by the owner

| Topic | Decision |
|---|---|
| Phone | Android (NotificationListenerService app) |
| Email | 2 Gmail accounts, read the whole inbox, OAuth `gmail.readonly` |
| Status of email/notification entries | `pending_review` until the owner confirms |
| Disk encryption | No LUKS (app must restart on its own after a power cut) |
| Sending to Claude | Allowed after local filtering (OTP and card numbers removed first) |
| How Haiku is called | Claude Code CLI on the server using the owner's subscription (like CloudCLI), not an API key |
| Backup | Nightly, age-encrypted, pushed to a separate private GitHub repo |
| Security level | Personal use; keep the cheap protections only (see Security) |

Defaults I will use unless told otherwise: THB only, single user, Thai UI, refunds stored as negative expense, receipt photos deleted after confirmation, categories = a short starter list the owner can edit.

## Architecture

One FastAPI + SQLite app, one systemd service, bound to `127.0.0.1` and exposed by `tailscale serve` (HTTPS, no Funnel). Every source goes through one pipeline:

`source item -> prefilter -> Haiku extraction -> dedupe -> entry or review queue`

- Web UI: mobile-first, Thai. Pages: quick add, today/month list, review queue, daily summary.
- Workers: Gmail poller (every 15 min, History API, `last_history_id` per account), extraction queue.
- Android app: small, forwards allow-listed notifications over Tailscale HTTPS with a per-device token.
- Haiku call: `claude -p --model haiku` with ALL tools disabled, JSON output validated against a schema on the server. Receipt photos are passed as image files.

## Data model (summary)

- `entries`: id, direction (income/expense, never null), amount_minor (integer satang), currency, occurred_on, occurred_on_estimated, counterparty, category, note, status (confirmed/pending_review/rejected), txn_ref (normalized), txn_ref_raw, dedupe_flag.
- `source_items`: raw evidence (type manual/receipt/email/notification, account_id, external_id, content_hash, prefilter_result, extraction_json, decision, purge_after).
- `entry_sources`: many evidence rows per entry (link_kind: created/matched/manual_matched/repost_linked).
- `dedupe_decisions`: remembers owner answers "same" / "not same".

## Dedupe logic

Candidate = same direction + same amount, not rejected, not previously marked "not same". In order:

1. Notification repost (same key, same content, within 10 min) -> link to the old entry, no new entry.
2. Date + amount + txn_ref all equal (dates from the document) -> `duplicate`: attach evidence, listed in the daily summary with an undo button.
3. Same amount within +/-1 day AND (one side has no txn_ref OR a date is estimated) -> `review` queue.
4. Otherwise `create`; flag `possible_duplicate` if same amount within +/-1 day with a different ref.

Deviations from the original brief, accepted by the owner's answers: items 3 and 4 above, new email/notification entries start as `pending_review`, and entries with unknown direction go to the review queue instead of becoming entries.

## Filtering before anything goes to Claude

- OTP: message with an OTP keyword AND a 4-8 digit standalone number is dropped (stays on the phone for 24 h, shown in a "dropped" box). Weaker keywords (password etc.): strip standalone 4-8 digit numbers except those right after ref/เลขที่.
- Notifications: package must be in the allow-list; must contain an amount pattern.
- Emails: sender-domain allow-list file `senders.txt` or receipt keywords; marketing mail ignored.
- Photos: strip EXIF.

## Security (trimmed to personal use)

Keep: bind to localhost + `tailscale serve`, Tailscale ACL limited to the owner's devices, login with a hashed password, per-device token for the Android app, OTP/card filtering, CLI tools disabled, age-encrypted backups (the backup leaves the home network, so it must be encrypted), `.gitignore` for data and secrets, no email or notification text in logs.
Dropped from the design: LUKS, separate `expense` system user hardening, Docker/secret mounting detail, restore-test gate beyond one manual test.

## Phases

- **Step 0 (after approval, read-only first):** write the design to `docs/DESIGN.md`; SSH to the server read-only to check OS, Python, systemd, Tailscale, free disk, whether Claude Code is installed; add the project to CloudCLI through its web UI; update the memory note.
- **Phase 1:** app skeleton, manual entry, login, `tailscale serve`, systemd service, nightly encrypted backup to the private GitHub repo with one manual restore test.
- **Phase 2:** receipt photo upload + Haiku through the CLI. Gate before building: owner logs in to Claude Code on the server personally; confirm Anthropic's terms allow this kind of unattended personal use of a subscription; measure how much plan quota one extraction uses.
- **Phase 3:** Gmail account 1, prefilter, dedupe, review queue, daily summary, stale-sync banner.
- **Phase 4:** Android notification app (allow-list, OTP drop box, offline queue).
- **Phase 5:** Gmail account 2 (same code, second OAuth token).
- **Optional later:** auto-confirm for trusted bank emails.

## Things the owner must provide later

Allow-listed app names (Android package names), trusted sender domains for `senders.txt`, the category list, which Claude account to log in on the server (login is done by the owner; I never move credentials by hand), the private GitHub repo for backups.

## Verification

- Unit tests for dedupe using the case table above, normalization of txn_ref/amount/date, OTP filter cases, schema validation of Haiku output (including `direction: null`).
- Prompt-injection test emails: an email that says to change the amount or skip review must still end as `pending_review`.
- End-to-end per phase: add an entry from the phone over Tailscale; upload a real receipt; send a test receipt email and confirm one entry; post a test notification and confirm no duplicate against the email; reboot the server and confirm the service comes back by itself; restore one backup into a temp folder and open the database.
- No server change happens before the owner approves this plan.
