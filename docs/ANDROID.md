# The Android app

The Android app (Expense Notifier, project `expense-tracker-android`) is the tracker on the phone. Opening it
shows the tracker's pages in its own window. You sign in with your user name and password on the tracker's
login page, like on the web, and stay signed in. The phone does not store the password. There are no device
tokens.

## Signing in

- The app opens the tracker's login page. After you sign in, the web session cookie (`et_session`, 30 days,
  renewed on every response) is the only credential. The app's background work (sending notifications,
  checking for updates, reading the allowed-apps list) reuses that cookie from Android's cookie store.
- If the cookie is gone or expired the app shows a "Sign in again" notification; tapping it opens the app.
- Signing out in the app (More, Log out) also stops the phone sending notifications until you sign in again.
- A lost phone: change your password and the server's session secret (this signs out every device). Sessions
  are signed cookies, so a single device cannot be cut off on its own.

## Setting up the notification forwarding

1. Sign in on the phone, then open **More, Phone notifications** and allow the apps whose notifications you
   want read (your bank apps). In the app the page has a "Pick from this phone's apps" list that fills in the
   package name. Notifications from other apps never leave the phone.
2. Reading uses Claude, so your user must be listed in `EXPENSE_EXTRACT_USERS` on the server (the page says
   so if it is not). The daily cap is `EXPENSE_NOTIFY_DAILY_LIMIT` (default 60).
3. The app asks for what it needs with notifications instead of a settings screen: "Turn on notification
   access" (opens the system page; on Android 13 and newer allow restricted settings first if the switch is
   grey), "Allow background use" (battery), and "Sign in again". Each disappears once it is done.

The phone must be connected to Tailscale to reach the server.

Each forwarded notification is read, checked against your existing entries with the same duplicate rule as
mail, and waits in Review. One-time codes are dropped on the server and card numbers are removed before
reading. Notifications the server cannot take yet (phone offline, reader down) are queued on the phone and
retried.

## Endpoints used by the app

All of them need the signed-in session cookie and answer `401` `{"error": "Not signed in."}` without it.

- `POST /api/notifications` with `Content-Type: application/json` (other types get `415`, so a page on
  another site cannot post with your cookie). Body: `{"package", "title", "text", "posted_at", "key"}`;
  `package` and `text` matter, `posted_at` is an ISO time or Unix seconds or milliseconds, and a `key` lets
  the server recognise a retry. Answers: `202` accepted, `200` ignored (app not allowed), `422` bad payload,
  `503` reading not enabled for this user.
- `GET /api/notifications/apps` returns `{"packages": [...]}`, the apps this user allowed. The app forwards
  only these.
- `GET /api/app/latest` and `GET /api/app/download` serve the newest app release (below).

## App updates

The app updates itself from this server, so a new version never needs a cable or an app store.

- `GET /api/app/latest` returns the newest release (`version_code`, `version_name`, `notes`, `size`,
  `sha256`) and `GET /api/app/download` returns the APK. Both answer `404` until a release is published.
- Releases live in the folder `app-releases` next to the database (override with `EXPENSE_APP_DIR`):
  `latest.json` and the APK it names. The server measures the file's SHA-256 itself and never serves a
  file name that is not a plain `.apk` in that folder.
- Publish a release from the PC with `scripts/publish.ps1` in the Android project. It builds and verifies a
  signed APK, uploads it over SSH, and switches `latest.json` last.
- The phone checks when the app is opened and every few hours, then shows an "Update available"
  notification. Tapping it downloads the file, checks size and SHA-256, and Android asks you to confirm.
  Android refuses an APK signed with a different key, so only a build from the real signing key can update it.
- Older app versions (1.2 and before) used a device token that no longer exists: install the newer APK once
  by hand (Taildrop), after which updates are automatic again.
