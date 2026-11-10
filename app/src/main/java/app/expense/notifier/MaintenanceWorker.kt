package app.expense.notifier

import android.content.Context
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import java.io.File
import java.util.concurrent.TimeUnit

/** Keeps the app in step with the tracker: which apps to forward, whether an update exists, what still needs the user. */
object Maintenance {
    fun run(context: Context) {
        val prefs = Prefs(context)
        val session = Auth.session()
        when (val apps = AllowList.fetch(session)) {
            is AppsResult.Ok -> {
                prefs.allowedPackages = apps.packages
                prefs.authFailed = false
            }
            AppsResult.AuthFailed -> prefs.authFailed = true
            is AppsResult.Failed -> {}  // offline: keep the list we have
        }
        if (!prefs.authFailed) {
            when (val albums = AllowList.fetch(session, "/api/photos/albums", "albums")) {
                is AppsResult.Ok -> prefs.allowedAlbums = albums.packages
                AppsResult.AuthFailed -> prefs.authFailed = true
                is AppsResult.Failed -> {}  // offline: keep the list we have
            }
        }
        if (!prefs.authFailed) {
            PhotoWorker.ensureWatching(context)
            PhotoWorker.scanNow(context)  // the backup scan, in case a picture trigger was missed
            when (val check = UpdateClient(session).check(Installer.installedVersionCode(context))) {
                is UpdateCheck.Available -> prefs.availableUpdate = check.info
                UpdateCheck.UpToDate -> prefs.availableUpdate = null
                UpdateCheck.AuthFailed -> prefs.authFailed = true
                is UpdateCheck.Failed -> {}
            }
        }
        Setup.refresh(context)
    }
}

class MaintenanceWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        Maintenance.run(applicationContext)
        return Result.success()
    }

    companion object {
        private val online = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

        /** Every six hours, so a phone nobody opens still learns about updates and a changed app list. */
        fun schedule(context: Context) {
            val request = PeriodicWorkRequestBuilder<MaintenanceWorker>(6, TimeUnit.HOURS).setConstraints(online).build()
            WorkManager.getInstance(context)
                .enqueueUniquePeriodicWork("maintenance", ExistingPeriodicWorkPolicy.KEEP, request)
        }

        fun enqueueNow(context: Context) {
            val request = OneTimeWorkRequestBuilder<MaintenanceWorker>().setConstraints(online).build()
            WorkManager.getInstance(context).enqueueUniqueWork("maintenance-now", ExistingWorkPolicy.REPLACE, request)
        }
    }
}

/** Downloads the offered update and hands it to Android, which asks the user to confirm. */
class InstallWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val app = applicationContext
        val info = Prefs(app).availableUpdate?.takeIf { it.isNewerThan(Installer.installedVersionCode(app)) } ?: return Result.success()
        val file = File(app.cacheDir, "update.apk")
        when (val result = UpdateClient(Auth.session()).download(info, file)) {
            is DownloadResult.Ok -> try {
                Installer.install(app, result.file)
            } catch (e: Exception) {
                Setup.post(app, Setup.Need.UPDATE_FAILED)
            } finally {
                file.delete()  // Android keeps its own copy once the install session is committed
            }
            is DownloadResult.Failed -> Setup.post(app, Setup.Need.UPDATE_FAILED)
        }
        return Result.success()
    }

    companion object {
        fun enqueue(context: Context) {
            val request = OneTimeWorkRequestBuilder<InstallWorker>()
                .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                .build()
            WorkManager.getInstance(context).enqueueUniqueWork("install-update", ExistingWorkPolicy.KEEP, request)
        }
    }
}
