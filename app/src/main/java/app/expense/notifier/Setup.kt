package app.expense.notifier

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.PowerManager
import android.provider.Settings

/** What the app needs from the user. There is no settings screen: each need is a notification that opens the right place. */
object Setup {
    enum class Need(val id: Int, val title: String, val text: String) {
        NOTIFICATION_ACCESS(10, "Turn on notification access", "Tap to allow Expense Notifier to read notifications from your bank apps."),
        BATTERY(11, "Allow background use", "Tap so Android does not stop forwarding notifications."),
        SIGN_IN(12, "Sign in again", "Tap to open the app and sign in."),
        PHOTOS(15, "Allow access to photos", "Tap to let Expense Notifier look for payment slips in the albums you chose."),
        UPDATE(13, "App update available", "Tap to install the new version."),
        UPDATE_FAILED(14, "The update was not installed", "Tap to try again."),
    }

    /** Pure decision, unit tested: which needs are open for these facts. */
    fun needs(
        accessOn: Boolean, batteryOk: Boolean, signedIn: Boolean, updateOffered: Boolean, photosNeeded: Boolean = false,
    ): Set<Need> = buildSet {
        if (!signedIn) add(Need.SIGN_IN)
        if (photosNeeded) add(Need.PHOTOS)
        if (!accessOn) add(Need.NOTIFICATION_ACCESS)
        if (!batteryOk) add(Need.BATTERY)
        if (updateOffered) add(Need.UPDATE)
    }

    /** Posts a notification for each open need and removes the ones that are done. Safe to call often. */
    fun refresh(context: Context) {
        val app = context.applicationContext
        val prefs = Prefs(app)
        val enabled = Settings.Secure.getString(app.contentResolver, "enabled_notification_listeners")?.contains(app.packageName) == true
        val batteryOk = app.getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(app.packageName)
        val signedIn = Auth.cookie() != null && !prefs.authFailed
        val offered = prefs.availableUpdate?.isNewerThan(Installer.installedVersionCode(app)) == true
        val open = needs(enabled, batteryOk, signedIn, offered, PhotoSync.needsPermission(app))
        val manager = app.getSystemService(NotificationManager::class.java)
        for (need in Need.entries) {
            if (need == Need.UPDATE_FAILED) continue  // posted by the installer, cleared by a new attempt
            if (need in open) post(app, need) else manager.cancel(need.id)
        }
    }

    fun post(context: Context, need: Need) {
        if (Build.VERSION.SDK_INT >= 33 &&
            context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            return  // the app asks for this permission when it opens
        }
        val manager = context.getSystemService(NotificationManager::class.java)
        val channel = if (need == Need.UPDATE || need == Need.UPDATE_FAILED) UPDATES else SETUP
        manager.createNotificationChannel(
            NotificationChannel(channel, if (channel == UPDATES) "App updates" else "Setup needed", NotificationManager.IMPORTANCE_DEFAULT),
        )
        val notification = Notification.Builder(context, channel)
            .setSmallIcon(android.R.drawable.stat_sys_warning)
            .setContentTitle(need.title)
            .setContentText(need.text)
            .setContentIntent(target(context, need))
            .setOnlyAlertOnce(true)  // reposting the same need stays quiet
            .build()
        manager.notify(need.id, notification)
    }

    private fun target(context: Context, need: Need): PendingIntent {
        val intent = when (need) {
            Need.NOTIFICATION_ACCESS -> Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)
            Need.BATTERY -> Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:${context.packageName}"))
            Need.SIGN_IN -> Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP)
            Need.PHOTOS -> Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:${context.packageName}"))
            Need.UPDATE, Need.UPDATE_FAILED -> Intent(context, UpdateActivity::class.java)
        }
        return PendingIntent.getActivity(context, need.id, intent, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
    }

    private const val SETUP = "setup"
    private const val UPDATES = "updates"
}
