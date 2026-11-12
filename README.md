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

`/receipt` takes a photo, strips location data, and asks Gemini to read it through the Antigravity
CLI (`agy -p`, the successor of the Gemini CLI; Google closed Google sign-in in the Gemini CLI for
personal accounts). The photo and a JSON schema are put in an empty temporary folder and the answer
is validated again by the app. `agy` has its own tools and no switch to turn them off, so the guards
are the empty folder, default permissions (nothing is auto-approved), a hard timeout, and treating
anything but a clean SUCCESS as a failure. The owner always checks the result on a review page
before anything is saved, and the photo is deleted afterwards.

Switching it on (the owner does the sign-in; credentials are never copied between machines):

1. Run `agy` once on the machine that runs the app and sign in with Google.
2. In `.env` add `EXPENSE_READER_ENABLED=1` and `EXPENSE_EXTRACT_USERS=owner`
   (`EXPENSE_AGY_BIN` if `agy` is not on the PATH, `EXPENSE_READER_MODEL` to change the model;
   list ids with `agy models`).
3. Restart the app.

Privacy: receipt photos and the text of receipt mails and notifications (amounts, dates, references)
go to Google under the terms of the signed-in account. Free personal use may let Google use them to
improve its products. `agy` also keeps a local conversation history under `~/.gemini/antigravity-cli`
on that machine; it holds the same text and is not covered by the app's cleanup.
Each item takes roughly 5-20 seconds; `EXPENSE_RECEIPT_DAILY_LIMIT` caps the photos.
Category suggestions for new payees use the same `agy` (one extra call per unknown payee, 5-20 seconds):
only the payee name, the direction and your category names are sent. `EXPENSE_CATEGORY_DAILY_LIMIT` caps them.

Repository layout: the server is at the root (`app/`, `scripts/`, `tests/`, `deploy/`) and the Android app is in
`android/` (build and publish it from there with `android\scripts\publish.ps1`). Deploy only the server to thyme with
`git archive HEAD -- . ':(exclude)android' | ssh thyme@192.168.1.10 'tar -x -C ~/expense-tracker'`
(not the whole tree: the phone app does not belong on the server), then restart `expense-tracker`.

Slip photos from the phone (Android app 1.5): the owner picks albums (for example Screenshots) on the
Phone notifications and photos page. The app sends every new picture from those albums to
`POST /api/photos`; the reader decides whether each one is a payment slip or receipt, and real ones
wait in Review. Pictures in other albums never leave the phone, and the server does not keep any
picture. The same privacy note applies: a slip shows names, account numbers and amounts, and Google
reads it. `EXPENSE_PHOTO_DAILY_LIMIT` (default 40 per user per day) caps these reads.

## Statement import (CSV, Excel, K PLUS and TrueMoney PDF)

`/import` takes a statement, lets you map its columns, and creates entries that wait in Review.
K PLUS (KBank) and TrueMoney Wallet exports only come as password-protected PDFs, so those are read
directly (`app/statement_pdf.py`): type the PDF password on the upload form. It is used to open the
file and is never saved. The bank is detected from the file and the columns come pre-filled.

- Every row is checked against the balance printed on the statement (and K PLUS also against the
  totals printed on the first page). If anything does not add up the whole file is refused with the
  date, time and page of the row, so a misread layout cannot put wrong money in.
- Moves between your own accounts are left out so nothing is counted twice: TrueMoney top-ups from
  KBank, K PLUS payments to TrueMoney, and K PLUS transfers to or from your own name. The result page
  shows how many were left out.
- Each row gets a stable reference (account + date/time + balance), so importing a later statement
  that overlaps an earlier one finds the repeated rows as duplicates.
- K PLUS payee names are cleaned (`Paid for Ref X5526 HOMEPRO` becomes `HOMEPRO`). Debit card
  spending shows no shop name on the statement, and TrueMoney only shows merchant codes.
- Card refunds on K PLUS (Error Correction, Automatic Deposit, Refunded from Debit Card) are listed as
  income and matched to the card payment they reverse (same amount, up to 45 days earlier, latest first).
  A matched pair is tagged "Offset" and counts as nothing in the totals and stats. If either side is
  rejected or deleted, the other counts again. A refund with no matching payment stays plain income.
- Payments of the same amount inside one import are not flagged as "similar" when their references
  differ (six 29.00 coffees in a day). A similar entry from another source, such as a phone
  notification, is still flagged.
- A new bank layout or a changed PDF design makes the reader refuse the file; it never guesses.

## K PLUS movements (notification, LINE, bank mail)

One K PLUS movement can arrive up to five times: the K PLUS app notification, the "KBank Live" LINE
message, the bank's mail, a slip picture and a shop's receipt mail (Grab, Bolt, Shopee). Any of them can be
hours late and in any order, so each item is placed by the transaction time printed in its own text, and
whichever arrives first creates the entry. The others join it (same amount, same minute, at most one item per
source) and add what they know: payee, reference, balance, shop. Two equal payments in one minute stay two entries.

- The bank's own texts (K PLUS notification, KBank Live) are read by a pattern in `app/kbank.py`: no reader
  call, nothing leaves this machine. Add the K PLUS app on the "Phone notifications" page as usual.
- Card payments: the bank sends no mail for them. An expense seen by notification or LINE that still has no K PLUS
  mail `EXPENSE_CARD_HOLD_HOURS` (12) after its transaction time is labelled "Card payment" in its note. A bank
  mail that arrives later removes the label. Income is never a card payment. The label is a best guess until
  the wait has passed; labelling runs in `scripts/poll_mail.py` and whenever a bank text arrives.
- LINE: `scripts/poll_line.py` (on the PC, Windows Task Scheduler every 15 minutes) reads the room with
  line-cli and posts each message to `/api/notifications` as package `line.kbank` (no allow-list entry needed).
  Brave must be open with the LINE extension signed in. Set `EXPENSE_URL`, `EXPENSE_USER`, `EXPENSE_PASSWORD`,
  `EXPENSE_LINE_CLI` (path of `line.mjs`); optional `EXPENSE_LINE_ROOM`, `EXPENSE_LINE_COUNT` (40). It warns when
  the balances do not chain (a message was missed). LINE ToS does not bless automating a personal account: keep
  the pace low. LINE text goes only from the PC to this tracker.
- Account numbers: K PLUS and LINE show the 4 digits before the check digit (x1234-x), the PDF statement uses the last
  4. Put your full account numbers, comma separated, in `EXPENSE_KBANK_ACCOUNTS` in `.env` (never in the repo) and a
  later statement import recognises these rows as duplicates. Without it they are marked "similar" instead.
- Limits: only the English K PLUS notification text is parsed (Thai app language is not). Bank mails print the
  transaction time to the second and a transaction number; a failed-payment mail ("(Failure)") is ignored. A mail
  whose time the reader cannot find is matched within 30 minutes of its sent time.

## Mail (Phase 3)

`python -m scripts.poll_mail` runs every 15 minutes (`deploy/expense-mail.timer`). For each account in the
secrets file it opens the INBOX read-only over IMAP (EXAMINE, `BODY.PEEK`, so nothing in the
mailbox can change), then for every new message:

1. Messages with a one-time code are dropped on the server and never sent to the reader.
2. Anything that does not look like a receipt (no keyword, sender not in `senders.txt`) is ignored.
3. The rest is read by Gemini through `agy` (same call as photos, text in the prompt).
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
