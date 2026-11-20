package app.expense.notifier

import android.Manifest
import android.app.Activity
import android.os.Build

/** What every screen of the app does when it starts: ask once for notifications and pictures, and send what is queued. */
object Startup {
    const val REQ_PHOTOS = 2

    fun onCreate(activity: Activity) {
        // Notifications are how the app asks for anything, so ask for the permission to show them once.
        val prefs = Prefs(activity)
        if (Build.VERSION.SDK_INT >= 33 && !prefs.askedNotificationPermission) {
            prefs.askedNotificationPermission = true
            activity.requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 1)
        }
        MaintenanceWorker.schedule(activity)
    }

    fun onResume(activity: Activity) {
        askForPhotos(activity)
        Setup.refresh(activity)
        if (Auth.cookie() != null) {
            SendWorker.enqueue(activity)  // anything queued while signed out goes now
            app.expense.notifier.widget.WidgetWorker.refreshNow(activity)
        }
    }

    fun onPermissionResult(activity: Activity, requestCode: Int) {
        if (requestCode == REQ_PHOTOS) {
            Setup.refresh(activity)
            PhotoWorker.ensureWatching(activity)
            PhotoWorker.scanNow(activity)
        }
    }

    /** Asks once for access to pictures when albums are allowed on the tracker; after that a notification points to the settings. */
    private fun askForPhotos(activity: Activity) {
        val prefs = Prefs(activity)
        if (prefs.askedPhotoPermission || !PhotoSync.needsPermission(activity)) return
        prefs.askedPhotoPermission = true
        val permission = if (Build.VERSION.SDK_INT >= 33) Manifest.permission.READ_MEDIA_IMAGES else Manifest.permission.READ_EXTERNAL_STORAGE
        activity.requestPermissions(arrayOf(permission), REQ_PHOTOS)
    }
}
