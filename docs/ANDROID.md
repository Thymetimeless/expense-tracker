# Reading phone notifications

The server accepts notifications from an Android phone at `POST /api/notifications`. Each one from an
allowed app is read, checked against your existing entries with the same duplicate rule as mail, and
waits in Review. One-time codes are dropped on the server and card numbers are removed before reading.

## One-time setup on the server side

1. Open **Phone notifications** in the app (More, then Phone notifications on a phone).
2. Add a device ("My phone"). Copy the token now: it is shown once and only its hash is stored.
3. Add the Android package name of each app whose notifications you want read, for example your bank app.
   Notifications from any other app are ignored.
4. Reading uses Claude, so your user must be listed in `EXPENSE_EXTRACT_USERS` on the server (the
   page tells you if it is not). The daily cap is `EXPENSE_NOTIFY_DAILY_LIMIT` (default 60).

The phone must be connected to Tailscale to reach the server.

## With the Android app (recommended)

The companion app `expense-tracker-android` (Expense Notifier) does the phone side: you pick the apps in
a list, it keeps a local queue so nothing is lost while the phone is offline, and it stores the token
encrypted in the Android Keystore. Its README has the install steps. In short: install the APK, paste
the device token, turn on notification access, tick your bank apps, and add the same package names on the
Phone notifications page. The Tasker route below does the same job with more manual setup.

## Using the whole tracker inside the app

Opening the app shows the tracker's web pages in its own window, signed in with the device token, so there
is no browser and no password. Every page and form works (entries, review, stats, import, recurring, receipt
photos, categories, devices). The app calls `GET /app/enter` with the token in the `Authorization` header;
the server answers with a normal session cookie and sends the page to `/`. The token is never put in a URL.

- The app signs in again each time it starts, and when the session ends (it lasts 30 days).
- Inside the app the More page shows "App settings" (server address, token, apps to forward, updates) and
  hides Log out. The app is recognised by `ExpenseNotifier/<version>` in the user agent.
- Revoking a device stops new sign-ins at once. A session that device already started keeps working until it
  expires, so revoke and also change the password if a phone is lost.
- Links to other websites open in the phone's browser. File pickers (receipt photos, statements) are the
  system's own.

## App updates

The Android app updates itself from this server, so a new version never needs a cable or an app store.

- Endpoints (device token required, like the notification endpoint): `GET /api/app/latest` returns the
  newest release (`version_code`, `version_name`, `notes`, `size`, `sha256`) and `GET /api/app/download`
  returns the APK. Both answer `404` until a release is published.
- Releases live in the folder `app-releases` next to the database (override with `EXPENSE_APP_DIR`):
  `latest.json` and the APK it names. The server measures the file's SHA-256 itself and never serves a
  file name that is not a plain `.apk` in that folder.
- Publish a release from the PC with `scripts/publish.ps1` in the Android project. It builds and verifies a
  signed APK, uploads it over SSH, and switches `latest.json` last.
- The phone checks when the app is opened and every few hours, and asks the user to confirm each install.
  Android refuses an APK signed with a different key, so only a build from the real signing key can update it.

## Request format

```
POST https://thyme.example.ts.net/api/notifications
Authorization: Bearer etn_...
Content-Type: application/json

{"package": "com.example.bank", "title": "Payment", "text": "You paid 245.00 THB to ...",
 "posted_at": 1794045600000, "key": "optional notification id"}
```

- `package` and `text` are what matters. `title`, `posted_at` (ISO time, Unix seconds or milliseconds) and
  `key` are optional. A `key` lets the server recognise a retry of the same notification.
- Answers: `202` accepted (read in the background), `200` ignored (app not allowed), `401` bad or revoked
  token, `422` bad payload, `503` reading not enabled for this user.

## With Tasker

1. Profile: Event > UI > Notification, and pick the owner app (one profile per app is simplest).
2. Task: Net > HTTP Request. Method POST, the URL above, Headers
   `Authorization: Bearer YOUR_TOKEN` and `Content-Type: application/json`, and a body like the one above.
3. Put the notification's title and text into the body with Tasker's event variables. Which variable holds
   which part differs between Tasker versions, so first add a Flash action that shows `%evtprm1`, `%evtprm2`,
   `%evtprm3` and `%evtprm4` for a real notification, then use the right ones.
4. Write the package name into the body as plain text (one profile per app makes this a fixed value).

MacroDroid and other automation apps work the same way: trigger on a notification, send that JSON.

## Checking it works

Send a test with curl from a computer on the tailnet:

```
curl -X POST https://thyme.example.ts.net/api/notifications \
  -H "Authorization: Bearer YOUR_TOKEN" -H "Content-Type: application/json" \
  -d '{"package":"com.example.bank","title":"Test","text":"You paid 10.00 THB to Test Shop"}'
```

A `202` means it was accepted. A few seconds later the entry appears in Review. If the app is not on the
allow-list the answer is `200` with `"status": "ignored"`.
