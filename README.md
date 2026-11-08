# Expense Notifier (Android)

A small Android app that forwards notifications from the apps you pick to the expense tracker server
(`POST /api/notifications`, see the tracker's `docs/ANDROID.md`). It does nothing else: no analytics, no
other network calls, no backup of its settings.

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

The debug APK is signed with the debug key in `~/.android/debug.keystore`. Keep that file: an update only
installs over the old app when it is signed with the same key.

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
