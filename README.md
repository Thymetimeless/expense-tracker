# Expense Tracker

Personal income and expense log. Phase 1: login, manual entry, monthly list, nightly encrypted
backup. Design and later phases: `docs/DESIGN.md`. Requirements: `docs/BRIEF.md`.

## Run locally

```
uv venv --python 3.12 .venv
uv pip install --python .venv/Scripts/python.exe -r requirements-dev.txt   # Linux: .venv/bin/python
.venv/Scripts/python.exe -m pytest
EXPENSE_DB=data/expense.db .venv/Scripts/python.exe -m app.users add YOURNAME
EXPENSE_DB=data/expense.db .venv/Scripts/python.exe -m uvicorn app.main:create_app --factory --port 8780
```

Open http://127.0.0.1:8780. The app only listens on localhost; expose it with `tailscale serve`.

## Deploy to the server (user service, no sudo)

The server `thyme@192.168.1.10` already runs other services (ports 3000, 3306, 4040, 1242), so
this app uses port 8780.

1. Copy the project (without `.venv`, `data`, `.env`) to `~/expense-tracker`.
2. `uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -r requirements.txt`
   (install `uv` into `~/.local/bin` first; the system Python has no venv/pip).
3. `cp .env.example .env`, edit the values, then create users with
   `set -a; . ./.env; set +a; .venv/bin/python -m app.users add NAME` (see Users below).
4. `cp deploy/*.service deploy/*.timer ~/.config/systemd/user/ && systemctl --user daemon-reload`
5. `systemctl --user enable --now expense-tracker.service`
6. Tailscale is installed on the server (needs `sudo tailscale up` login once), then
   `sudo tailscale serve --bg 8780` publishes the app over HTTPS inside the tailnet only
   (never enable Funnel).
7. Backup: install the `age` binary into `~/.local/bin`, set `EXPENSE_AGE_RECIPIENT` (public key
   only; keep the private key off the server), then
   `systemctl --user enable --now expense-backup.timer`.

## Users

Several people can use the app; each user only sees their own entries. There is no sign-up
page: users are managed on the server.

```
python -m app.users add NAME            # prompts for a password (min 6 characters)
python -m app.users add NAME --password-stdin
python -m app.users passwd NAME
python -m app.users list
```

## Receipt photos (Phase 2)

`/receipt` takes a photo, strips location data, and asks Claude Haiku (`claude-haiku-5-5`) to read it
through the Claude Code CLI: `claude -p` with every tool disabled, the image sent as a base64
block, JSON schema output, run from an empty temporary folder. The owner always checks the result
on a review page before anything is saved, and the photo is deleted afterwards.

Switching it on (the owner does the login, credentials are never copied between machines):

1. On the server: `ssh -t thyme@192.168.1.10 ~/.local/bin/claude` and sign in with the
   subscription (browser link). Do not set `ANTHROPIC_API_KEY`; the app removes it from the
   environment of the child process so billing stays on the login.
2. In `~/expense-tracker/.env` add `EXPENSE_CLAUDE_ENABLED=1`,
   `EXPENSE_CLAUDE_BIN=/home/thyme/.local/bin/claude` and `EXPENSE_EXTRACT_USERS=owner`.
3. `systemctl --user restart expense-tracker`.

Terms: Anthropic allows using your own subscription for your own use of Claude Code, but not
routing other people's requests through it. That is why only users named in
`EXPENSE_EXTRACT_USERS` get the feature. A friend's receipts need their own login or an API key
(`EXPENSE_CLAUDE_USE_API_KEY=1`). Each photo uses a little of the plan's usage limit (about 4-8
seconds per photo with `--effort low`); `EXPENSE_RECEIPT_DAILY_LIMIT` caps it.

## Mail (Phase 3)

`python -m scripts.poll_mail` runs every 15 minutes (`deploy/expense-mail.timer`). For each account in the
secrets file it opens the INBOX read-only over IMAP (EXAMINE, `BODY.PEEK`, so nothing in the
mailbox can change), then for every new message:

1. Messages with a one-time code are dropped on the server and never sent to Claude.
2. Anything that does not look like a receipt (no keyword, sender not in `senders.txt`) is ignored.
3. The rest is read by Claude (same locked-down CLI call as photos, text input).
4. Duplicates are found by date + amount + transaction number. A match is attached to the existing
   entry. A missing reference or an estimated date goes to review instead of being guessed.
5. New entries are created as `pending_review` and do not count in totals until the owner confirms
   them on the Review page. Items with no amount or no income/expense are listed under "Needs details".

Secrets file (mode 600, outside the repo, backed up nowhere):

```
{"accounts": [{"username": "owner", "address": "you@gmail.com", "app_password": "xxxx xxxx xxxx xxxx"}]}
```

Gmail needs 2-Step Verification and an app password (https://myaccount.google.com/apppasswords).
The OAuth route (`gmail.readonly`) was set up in Google Cloud but not used: an app in Testing
status loses its tokens every 7 days and Production needs a verified domain.

## Notes

- Amounts are integer satang. Dates use Asia/Bangkok.
- "Delete" marks an entry `rejected`; the row stays in the database.
- Login lock (5 wrong passwords -> 60 s) is per username, so one person cannot lock out another.
- Data, receipts, `.env` and backups are git-ignored. Backups go to a separate private repo.
