package app.expense.notifier

import android.app.Notification
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification

/** Sees every notification, keeps only those of the apps the user picked, and queues them for sending. */
class NotificationService : NotificationListenerService() {
    override fun onListenerConnected() {
        // Keeps the app list and update checks current even if the app's screen is never opened.
        MaintenanceWorker.schedule(this)
        MaintenanceWorker.enqueueNow(this)
    }

    override fun onNotificationPosted(sbn: StatusBarNotification) {
        val prefs = Prefs(this)
        val pkg = sbn.packageName
        if (pkg == packageName || pkg !in prefs.allowedPackages) return
        val notification = sbn.notification
        if (notification.flags and Notification.FLAG_GROUP_SUMMARY != 0) return  // the summary repeats its children

        val extras = notification.extras
        val title = extras.getCharSequence(Notification.EXTRA_TITLE)?.toString()
        val text = Payload.pickText(
            extras.getCharSequence(Notification.EXTRA_TEXT),
            extras.getCharSequence(Notification.EXTRA_BIG_TEXT),
            extras.getCharSequenceArray(Notification.EXTRA_TEXT_LINES),
        )
        if (title.isNullOrBlank() && text.isBlank()) return

        Queue(this).add(Payload.build(pkg, title, text, sbn.postTime, sbn.key))
        SendWorker.enqueue(this)
    }
}
