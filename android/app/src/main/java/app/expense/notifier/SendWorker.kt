package app.expense.notifier

import android.content.Context
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import java.util.concurrent.TimeUnit

/** Sends the queue whenever the phone has a network, retrying with a growing delay. */
class SendWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val prefs = Prefs(applicationContext)
        val outcome = Drainer(store = Queue(applicationContext), send = Sender(Auth.session())::post).run()
        return when (outcome) {
            Drainer.Outcome.DONE -> {
                prefs.authFailed = false
                Result.success()
            }
            Drainer.Outcome.RETRY -> Result.retry()
            Drainer.Outcome.AUTH_FAILED -> {
                // Everything stays queued; signing in again (the notification opens the app) sends it.
                prefs.authFailed = true
                Setup.refresh(applicationContext)
                Result.success()
            }
        }
    }

    companion object {
        /**
         * Sends the queue now. REPLACE cancels a run waiting out its retry delay, so opening the app or a new
         * notification after Tailscale comes back sends at once instead of after hours of backoff. A run cut off
         * mid-send may post an item twice; the server ignores a notification it has already seen.
         */
        fun enqueue(context: Context) {
            val request = OneTimeWorkRequestBuilder<SendWorker>()
                .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
                .build()
            WorkManager.getInstance(context).enqueueUniqueWork("send-queue", ExistingWorkPolicy.REPLACE, request)
        }
    }
}
