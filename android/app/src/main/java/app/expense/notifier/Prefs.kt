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

    /** The phone albums to watch for slips, as last downloaded from the tracker. Empty means no picture leaves the phone. */
    var allowedAlbums: Set<String>
        get() = prefs.getStringSet("albums", emptySet()) ?: emptySet()
        set(value) = prefs.edit().putStringSet("albums", HashSet(value)).apply()

    /** When the tracker process last started, as the Status page saw it. A different value later means it restarted. */
    var lastServerStart: String?
        get() = prefs.getString("last_server_start", null)
        set(value) = prefs.edit().putString("last_server_start", value).apply()

    /** Pictures added up to this time (Unix seconds) have been looked at. 0 means never scanned. */
    var lastPhotoScan: Long
        get() = prefs.getLong("last_photo_scan", 0L)
        set(value) = prefs.edit().putLong("last_photo_scan", value).apply()

    /** True for the one scan started by "Read photos since the 1st of this month": it may send up to 200 pictures. */
    var photoBackfill: Boolean
        get() = prefs.getBoolean("photo_backfill", false)
        set(value) = prefs.edit().putBoolean("photo_backfill", value).apply()

    /** True after the server refused the session cookie (expired or signed out), until a request works again. */
    var authFailed: Boolean
        get() = prefs.getBoolean("auth_failed", false)
        set(value) = prefs.edit().putBoolean("auth_failed", value).apply()

    /** The newer release the server offered at the last check, or null when the app is up to date. */
    var availableUpdate: UpdateInfo?
        get() = UpdateInfo.parse(prefs.getString("update_info", null))
        set(value) = prefs.edit().putString("update_info", value?.toJson()).apply()

    var askedPhotoPermission: Boolean
        get() = prefs.getBoolean("asked_photos", false)
        set(value) = prefs.edit().putBoolean("asked_photos", value).apply()

    /** The last `/api/widget` answer, so the home-screen widget can draw without the network. */
    var widgetData: String?
        get() = prefs.getString("widget_data", null)
        set(value) = prefs.edit().putString("widget_data", value).apply()

    /** The widget's theme key (see WidgetThemes). */
    var widgetTheme: String
        get() = prefs.getString("widget_theme", "light") ?: "light"
        set(value) = prefs.edit().putString("widget_theme", value).apply()

    /** How solid the widget's background is (0-100), or -1 for the theme's own default. */
    var widgetAlpha: Int
        get() = prefs.getInt("widget_alpha", -1)
        set(value) = prefs.edit().putInt("widget_alpha", value).apply()

    /** Hide the amounts on the home screen until the big number is tapped. */
    var widgetHide: Boolean
        get() = prefs.getBoolean("widget_hide", false)
        set(value) = prefs.edit().putBoolean("widget_hide", value).apply()

    var askedNotificationPermission: Boolean
        get() = prefs.getBoolean("asked_notifications", false)
        set(value) = prefs.edit().putBoolean("asked_notifications", value).apply()
}
