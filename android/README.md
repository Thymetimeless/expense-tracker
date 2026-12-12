# Expense Notifier (Android)

The tracker as a native Android app (Jetpack Compose). Every screen is native: Home, Entries, Add and Edit, Review,
Stats, Categories, Recurring entries, Phone notifications and photos, Import a statement, Receipt photos and the mails
that need details. You sign in with your user name and password. The app talks to the tracker's JSON API (`/api/...`,
see the tracker's `app/api.py`). It also forwards notifications from the apps you allow (`POST /api/notifications`, see
the tracker's `docs/ANDROID.md`), watches the photo albums you allow for payment slips, and updates itself. No
analytics, no other network calls. The website stays for use on a computer.

- Kotlin, Jetpack Compose with Material 3, WorkManager for retries. Plain `HttpURLConnection` and `org.json`, no network library. Min Android 8 (API 26).
- **Sign-in:** the web session cookie is the only credential. The background work (sending notifications,
  refreshing the allowed-apps list, checking for updates) reads that cookie from Android's cookie store and sends
  it as a `Cookie` header. The password is never stored on the phone. The server renews the cookie on every
  answer, and the app passes renewed cookies back to the store, so a phone that only sends notifications stays
  signed in.
- **Server address:** fixed at build time (`SERVER_URL` in `app/build.gradle.kts`): release uses `serverUrl` from
  `~/.gradle/gradle.properties` (kept out of the repo; `scripts/publish.ps1` refuses to build without it); debug uses `http://10.0.2.2:8792` (the emulator reaching a test server on the PC).
- **Apps to forward:** the list lives on the tracker (More, Phone notifications, which has a "Pick from this phone's
  apps" list inside the app). The app downloads it and forwards only those apps; nothing else leaves the phone.
- **Queue:** notifications are saved locally first, so nothing is lost while the phone is offline, Tailscale is off
  or you are signed out. Oldest first, growing delay between retries, items older than 3 days dropped, at most 500.

## What the app asks for, as notices on Home

| Notice | When | Tap opens |
|---|---|---|
| Sign in again | no session cookie, or the server refused it | the app (the login page) |
| Turn on notification access | the listener is off | Android's notification access page (on Android 13 and newer allow restricted settings first if the switch is grey) |
| Allow background use | the app is battery restricted | Android's "run in background" prompt |
| App update available | the server has a newer release | installs it (see Updates) |
| The update was not installed | download or install failed | tries again |

They appear at the top of Home when you open the app (never as phone notifications) and disappear when done.

## Build

Needs JDK 17 and the Android SDK (platform 35, build-tools 35.0.0). Put the SDK path in `local.properties`
(`sdk.dir=...`, not committed).

```
./gradlew testDebugUnitTest      # JVM unit tests
./gradlew assembleDebug          # app/build/outputs/apk/debug/app-debug.apk (talks to http://10.0.2.2:8792)
./gradlew assembleRelease        # signed release, needs EXPENSE_NOTIFIER_SIGNING (see below)
./gradlew :testnotify:assembleRelease  # the "Test notifier" app, see below
```

`testnotify/` is a separate small app (`app.expense.testnotify`) that posts K PLUS-style notifications on demand, so the
notification path can be tried without a real payment. It needs the demo server to run with
`EXPENSE_NOTIFY_ALIASES=app.expense.testnotify=com.kasikorn.retail.mbanking.wap`; never set that on the real server.
`testtruemoney/` (`app.expense.testtruemoney`, `./gradlew :testtruemoney:assembleRelease`) does the same for TrueMoney payment
notifications; add `,app.expense.testtruemoney=th.co.truemoney.wallet` to that setting.

## Install on the phone

1. Copy the release APK to the phone (Taildrop, USB, any file transfer) and open it. Android asks to allow installs from
   that app (Files, Chrome, ...): allow it for this one install.
2. Open Expense Notifier. It shows the tracker's login page: sign in.
3. Follow the notices on Home (notification access, background use). In More, Phone notifications, allow your bank apps.

The phone must be connected to Tailscale to reach the server. Releases 1.2 and older used a device token and cannot
update to this version by themselves: install this APK over them once by hand.

## Updates

The app updates itself from your tracker server, with no app store.

- It checks when you open the app and every six hours in the background, and shows an "App update available" notice on Home.
- Tapping it downloads the file, checks its SHA-256 and size, and hands it to Android, which asks "Do you want to update this
  app?". The first time, Android sends you to a page to allow this app to install updates (Install unknown apps): allow it,
  then tap the notice again.
- Sign-in, the allowed-apps list and notification access all survive an update.
- Safety: only a signed-in user can download, the hash is checked, and Android itself refuses an APK that is not signed with
  the same key as the installed app, so a tampered server cannot swap in another app.
- This is polling, not push: a new release shows up within a few hours, or when you open the app.

### Publishing a new version

```
.\scripts\publish.ps1 -VersionName 1.4 -Notes "What changed, in one line"
```

It raises `versionCode`, runs the unit tests, builds and verifies a signed release, uploads it to the server
(`~/expense-data/app-releases`) and switches `latest.json`. Then commit the version bump.

### The signing key

Releases are signed with a key kept outside the repo: `C:\Users\you\android-dev\keys\expense-notifier.jks`
with its passwords in `signing.properties` next to it. **Back both files up somewhere safe.** If the key is
lost, no update can install over the existing app: you would have to uninstall and reinstall once. Never commit
them. Build commands read the path from the `EXPENSE_NOTIFIER_SIGNING` environment variable.

Debug builds are signed with the debug key and also allow plain `http://`, only so the emulator can reach a test
server. They cannot be updated over a release build or the other way round.
