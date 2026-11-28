package app.expense.notifier.widget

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
import app.expense.notifier.Auth
import app.expense.notifier.Prefs
import app.expense.notifier.api.ApiClient
import app.expense.notifier.api.ApiException
import app.expense.notifier.api.widget
import java.util.concurrent.TimeUnit

/** Fetches `/api/widget` and redraws the home-screen widget. Does nothing when no widget is placed. */
class WidgetWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val app = applicationContext
        if (!ExpenseWidget.isPlaced(app)) return Result.success()
        val prefs = Prefs(app)
        try {
            prefs.widgetData = ApiClient(Auth.session()).widget()
            prefs.authFailed = false
        } catch (e: ApiException) {
            if (e.signedOut) prefs.authFailed = true  // otherwise offline: keep showing the last answer
        }
        ExpenseWidget.redraw(app, hideAgain = true)
        return Result.success()
    }

    companion object {
        private val online = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

        /** Every 15 minutes (Android's shortest period) while a widget is on the home screen. */
        fun schedule(context: Context) {
            val request = PeriodicWorkRequestBuilder<WidgetWorker>(15, TimeUnit.MINUTES).setConstraints(online).build()
            WorkManager.getInstance(context).enqueueUniquePeriodicWork("widget", ExistingPeriodicWorkPolicy.KEEP, request)
        }

        /** Right away: after the app saved, confirmed or deleted something, or a widget was just placed. */
        fun refreshNow(context: Context) {
            val request = OneTimeWorkRequestBuilder<WidgetWorker>().setConstraints(online).build()
            WorkManager.getInstance(context).enqueueUniqueWork("widget-now", ExistingWorkPolicy.REPLACE, request)
        }

        /** Shows today again 5 minutes after the last day tap (a newer tap restarts the wait). */
        fun backToTodayLater(context: Context) {
            val request = OneTimeWorkRequestBuilder<BackToTodayWorker>().setInitialDelay(PICK_MS, TimeUnit.MILLISECONDS).build()
            WorkManager.getInstance(context).enqueueUniqueWork("widget-today", ExistingWorkPolicy.REPLACE, request)
        }

        fun cancel(context: Context) {
            WorkManager.getInstance(context).cancelUniqueWork("widget")
        }
    }
}

/** Puts every placed widget back on today (see WidgetWorker.backToTodayLater). */
class BackToTodayWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        ExpenseWidget.redraw(applicationContext, backToToday = true)
        return Result.success()
    }
}
