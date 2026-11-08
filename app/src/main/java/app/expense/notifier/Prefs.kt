package app.expense.notifier

import android.content.Context
import android.content.SharedPreferences

/** Small things the app remembers between runs. There is no token and no password here. */
class Prefs(context: Context) {
    private val prefs: SharedPreferences = context.applicationContext.getSharedPreferences("settings", Context.MODE_PRIVATE)

    /** The apps to forward, as last downloaded from the tracker. Empty means nothing leaves the phone. */
    var allowedPackages: Set<String>
        get() = prefs.getStringSet("allowed", emptySet()) ?: emptySet()
        set(value) = prefs.edit().putStringSet("allowed", HashSet(value)).apply()

    /** True after the server refused the session cookie (expired or signed out), until a request works again. */
    var authFailed: Boolean
        get() = prefs.getBoolean("auth_failed", false)
        set(value) = prefs.edit().putBoolean("auth_failed", value).apply()

    /** The newer release the server offered at the last check, or null when the app is up to date. */
    var availableUpdate: UpdateInfo?
        get() = UpdateInfo.parse(prefs.getString("update_info", null))
        set(value) = prefs.edit().putString("update_info", value?.toJson()).apply()

    var askedNotificationPermission: Boolean
        get() = prefs.getBoolean("asked_notifications", false)
        set(value) = prefs.edit().putBoolean("asked_notifications", value).apply()
}
