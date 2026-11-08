package app.expense.notifier

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import java.util.concurrent.TimeUnit

/** Checks for a new version every few hours and tells the user once per version. */
class UpdateWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        UpdateChecker.run(applicationContext, notify = true)
        return Result.success()
    }

    companion object {
        fun schedule(context: Context) {
            val request = PeriodicWorkRequestBuilder<UpdateWorker>(6, TimeUnit.HOURS)
                .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                .build()
            WorkManager.getInstance(context)
                .enqueueUniquePeriodicWork("update-check", ExistingPeriodicWorkPolicy.KEEP, request)
        }
    }
}

object UpdateChecker {
    private const val CHANNEL = "updates"

    /** Asks the server and remembers the answer in [Prefs]. Call from a background thread. */
    fun run(context: Context, notify: Boolean): UpdateCheck? {
        val prefs = Prefs(context)
        if (!prefs.isConfigured) return null
        val client = try {
            UpdateClient(prefs.serverUrl, prefs.token, prefs.allowInsecure)
        } catch (e: IllegalArgumentException) {
            return null
        }
        val result = client.check(Installer.installedVersionCode(context))
        when (result) {
            is UpdateCheck.Available -> {
                prefs.availableUpdate = result.info
                if (notify && prefs.notifiedVersion < result.info.versionCode) {
                    if (announce(context, result.info)) prefs.notifiedVersion = result.info.versionCode
                }
            }
            UpdateCheck.UpToDate -> prefs.availableUpdate = null
            else -> {}
        }
        return result
    }

    private fun announce(context: Context, info: UpdateInfo): Boolean {
        if (Build.VERSION.SDK_INT >= 33 &&
            context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            return false  // the in-app banner still shows it
        }
        val manager = context.getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(NotificationChannel(CHANNEL, "App updates", NotificationManager.IMPORTANCE_DEFAULT))
        val open = PendingIntent.getActivity(
            context, 0, Intent(context, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val notification = android.app.Notification.Builder(context, CHANNEL)
            .setSmallIcon(android.R.drawable.stat_sys_download_done)
            .setContentTitle("Expense Notifier ${info.versionName} is available")
            .setContentText("Open the app and tap Install update.")
            .setContentIntent(open)
            .setAutoCancel(true)
            .build()
        manager.notify(1, notification)
        return true
    }
}
