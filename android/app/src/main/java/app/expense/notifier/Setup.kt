package app.expense.notifier

import android.app.NotificationManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.PowerManager
import android.provider.Settings
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow

/** What the app needs from the user. Shown as notices on Home when the app is opened, never as phone notifications. */
object Setup {
    enum class Need(val id: Int, val title: String, val text: String) {
        NOTIFICATION_ACCESS(10, "Turn on notification access", "Tap to allow Expense Notifier to read notifications from your bank apps."),
        BATTERY(11, "Allow background use", "Tap so Android does not stop forwarding notifications."),
        SIGN_IN(12, "Sign in again", "Tap to open the app and sign in."),
        PHOTOS(15, "Allow access to photos", "Tap to let Expense Notifier look for payment slips in the albums you chose."),
        UPDATE(13, "App update available", "Tap to install the new version."),
        UPDATE_FAILED(14, "The update was not installed", "Tap to try again."),
    }

    private val openNeeds = MutableStateFlow<Set<Need>>(emptySet())

    /** The needs found by the last [refresh], for the notices on Home. */
    val open: StateFlow<Set<Need>> = openNeeds

    /** Pure decision, unit tested: which needs are open for these facts. */
    fun needs(
        accessOn: Boolean, batteryOk: Boolean, signedIn: Boolean, updateOffered: Boolean, photosNeeded: Boolean = false,
        updateFailed: Boolean = false,
    ): Set<Need> = buildSet {
        if (!signedIn) add(Need.SIGN_IN)
        if (photosNeeded) add(Need.PHOTOS)
        if (!accessOn) add(Need.NOTIFICATION_ACCESS)
        if (!batteryOk) add(Need.BATTERY)
        if (updateOffered) add(Need.UPDATE)
        if (updateFailed) add(Need.UPDATE_FAILED)
    }

    /** Works out the open needs again. Safe to call often, from any thread. */
    fun refresh(context: Context) {
        val app = context.applicationContext
        val prefs = Prefs(app)
        val enabled = Settings.Secure.getString(app.contentResolver, "enabled_notification_listeners")?.contains(app.packageName) == true
        val batteryOk = app.getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(app.packageName)
        val signedIn = Auth.cookie() != null && !prefs.authFailed
        val offered = prefs.availableUpdate?.isNewerThan(Installer.installedVersionCode(app)) == true
        openNeeds.value = needs(enabled, batteryOk, signedIn, offered, PhotoSync.needsPermission(app), prefs.updateFailed)
        // Older versions posted these as phone notifications; clear any that are still showing.
        app.getSystemService(NotificationManager::class.java).cancelAll()
    }

    /** Records how the last update attempt ended: a failure stays on Home until an install succeeds. */
    fun updateFailed(context: Context, failed: Boolean) {
        Prefs(context).updateFailed = failed
        refresh(context)
    }

    /** Where tapping the notice for [need] goes. */
    fun intent(context: Context, need: Need): Intent = when (need) {
        Need.NOTIFICATION_ACCESS -> Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)
        Need.BATTERY -> Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:${context.packageName}"))
        Need.SIGN_IN -> Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP)
        Need.PHOTOS -> Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:${context.packageName}"))
        Need.UPDATE, Need.UPDATE_FAILED -> Intent(context, UpdateActivity::class.java)
    }
}
