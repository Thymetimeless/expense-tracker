# Expense Notifier (Android)

The tracker as an Android app. Opening it shows the tracker's web pages in the app's own window, signed in
with the device token (no browser, no password), so every page works: entries, review, stats, import,
recurring, receipt photos, categories. It also forwards notifications from the apps you pick
(`POST /api/notifications`, see the tracker's `docs/ANDROID.md`) and updates itself. No analytics, no other
network calls, no backup of its settings.

The screens are the website's, shown in a WebView, not rewritten as native screens. Settings (server address,
token, apps to forward, updates) are the one native screen: open it from More, then App settings.

- Kotlin, no UI libraries, one dependency (WorkManager for retries). Min Android 8 (API 26).
- Notifications are saved in a small local queue first, so nothing is lost while the phone is offline or
  Tailscale is off. They are sent oldest first, with a growing delay between retries. Items older than
  3 days are dropped, and the queue holds at most 500.
- The device token is encrypted with a key in the Android Keystore. The server address must be `https://`.
- Only apps ticked in the app are forwarded. Add the same apps on the tracker's Phone notifications page,
  or the server ignores them.

## Build

Needs JDK 17 and the Android SDK (platform 35, build-tools 35.0.0). Put the SDK path in `local.properties`
(`sdk.dir=...`, not committed).

```
./gradlew testDebugUnitTest      # JVM unit tests
./gradlew assembleDebug          # app/build/outputs/apk/debug/app-debug.apk
```

The debug APK is signed with the debug key in `~/.android/debug.keystore`. For the app you actually use, build the
signed release instead (see Updates below): `./gradlew assembleRelease` with `EXPENSE_NOTIFIER_SIGNING` set.

Optional check against a real server (skipped unless the variables are set):

```
EXPENSE_LIVE_URL=http://127.0.0.1:8792 EXPENSE_LIVE_TOKEN=etn_... EXPENSE_LIVE_PACKAGE=com.example.bank \
  ./gradlew testDebugUnitTest
```

## Install and set up on the phone

1. Copy `app-debug.apk` to the phone (USB, Taildrop, or any file transfer) and open it. Android asks to
   allow installs from that app (Files, Chrome, ...): allow it for this one install.
2. Open Expense Notifier. In the tracker, open Phone notifications, add a device and copy the token.
3. In the app paste the token (the address is already filled in), tap Save, then Test connection.
4. Tap Open notification access settings and turn the app on. On Android 13 and newer, if the switch is
   greyed out: Settings, Apps, Expense Notifier, three-dot menu, Allow restricted settings, then try again.
5. Tap Choose apps to forward and tick your bank and payment apps. Add the same package names on the
   tracker's Phone notifications page.
6. Tap Battery settings and set the app to Unrestricted (Samsung otherwise stops it in the background).

The phone must be connected to Tailscale to reach the server.

## Updates

The app updates itself from your tracker server, with no app store.

- It asks the server for the newest release when you open the app and every few hours in the background.
  When there is a newer one it shows a notification and an "Install update" button with the release notes.
- Tap Install update. The first time, Android sends you to a settings page to allow this app to install
  updates (Install unknown apps): allow it and tap Install update again. The app downloads the file, checks its
  SHA-256 and size, and hands it to Android, which asks "Do you want to update this app?". Tap Update.
- Settings, the token, the chosen apps and notification access all survive an update.
- Safety: only a device with a valid token can download, the hash is checked, and Android itself refuses an
  APK that is not signed with the same key as the installed app, so a tampered server cannot swap in another app.
- This is polling, not push: a new release shows up within a few hours, or straight away when you open the app
  and tap Check for updates.

### Publishing a new version

```
.\scripts\publish.ps1 -VersionName 1.2 -Notes "What changed, in one line"
```

It raises `versionCode`, runs the unit tests, builds and verifies a signed release, uploads it to the server
(`~/expense-data/app-releases`) and switches `latest.json`. Then commit the version bump.

### The signing key

Releases are signed with a key kept outside the repo: `C:\Users\you\android-dev\keys\expense-notifier.jks`
with its passwords in `signing.properties` next to it. **Back both files up somewhere safe.** If the key is
lost, no update can install over the existing app: you would have to uninstall and reinstall once. Never commit
them. Build commands read the path from the `EXPENSE_NOTIFIER_SIGNING` environment variable.

Debug builds (`assembleDebug`) are signed with the debug key and also allow plain `http://`, only so the emulator
can reach a test server. They cannot be updated over a release build or the other way round.
