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
        if (!prefs.isConfigured) {
            prefs.recordStatus("Not set up: add the server address and token.")
            return Result.success()
        }
        val sender = try {
            Sender(prefs.serverUrl, prefs.token, prefs.allowInsecure)
        } catch (e: IllegalArgumentException) {
            prefs.recordStatus(e.message ?: "Bad server address.")
            return Result.success()
        }
        val outcome = Drainer(
            store = Queue(applicationContext),
            send = sender::post,
            onSent = { prefs.sentCount = prefs.sentCount + 1 },
            onStatus = prefs::recordStatus,
        ).run()
        return when (outcome) {
            Drainer.Outcome.DONE -> Result.success()
            Drainer.Outcome.RETRY -> Result.retry()
            Drainer.Outcome.AUTH_FAILED -> Result.success()  // waits until the user fixes the token
        }
    }

    companion object {
        fun enqueue(context: Context) {
            val request = OneTimeWorkRequestBuilder<SendWorker>()
                .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
                .build()
            WorkManager.getInstance(context).enqueueUniqueWork("send-queue", ExistingWorkPolicy.APPEND_OR_REPLACE, request)
        }
    }
}
