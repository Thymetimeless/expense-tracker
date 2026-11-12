package app.expense.notifier

import android.Manifest
import android.content.ContentUris
import android.content.Context
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.os.Build
import android.provider.MediaStore
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import java.io.ByteArrayOutputStream
import java.util.concurrent.TimeUnit

/** Looks for new pictures in the albums the user allowed on the tracker and sends the ones that could be slips. */
object PhotoSync {
    fun hasPermission(context: Context): Boolean {
        val permission = if (Build.VERSION.SDK_INT >= 33) Manifest.permission.READ_MEDIA_IMAGES else Manifest.permission.READ_EXTERNAL_STORAGE
        return context.checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED
    }

    /** True when the user allowed albums on the tracker but the phone has not been given access to pictures yet. */
    fun needsPermission(context: Context): Boolean = Prefs(context).allowedAlbums.isNotEmpty() && !hasPermission(context)

    /** Scans, queues and sends. Returns null when there is nothing to do (no albums, or no access to pictures). */
    fun run(context: Context): Drainer.Outcome? {
        val prefs = Prefs(context)
        val albums = prefs.allowedAlbums
        if (albums.isEmpty() || !hasPermission(context)) return null
        val nowSec = System.currentTimeMillis() / 1000
        val found = Gallery.find(context, PhotoFilter.sinceSec(prefs.lastPhotoScan, nowSec))
        val queue = Queue(context, "photos.db")
        val limit = if (prefs.photoBackfill) PhotoFilter.BACKFILL_LIMIT else PhotoFilter.BATCH_LIMIT
        PhotoFilter.pick(found, albums, limit).forEach { queue.add(PhotoJob(it.id, it.album, it.addedSec).toJson()) }
        prefs.photoBackfill = false
        prefs.lastPhotoScan = PhotoFilter.nextMark(found, prefs.lastPhotoScan)
        val uploader = PhotoUploader(Auth.session())
        return Drainer(store = queue, send = { send(context, uploader, it) }).run()
    }

    private fun send(context: Context, uploader: PhotoUploader, payload: String): SendResult {
        val job = PhotoJob.parse(payload) ?: return SendResult.Rejected(0, "unreadable queue item")
        val jpeg = shrink(context, job.id) ?: return SendResult.Rejected(404, "the picture is gone")
        return uploader.post(jpeg, job.album, job.addedSec * 1000)
    }

    /** The picture as a JPEG whose longest side is at most 1568 pixels, or null when it cannot be read. */
    private fun shrink(context: Context, id: Long): ByteArray? = try {
        val uri = ContentUris.withAppendedId(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, id)
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        context.contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, bounds) }
        if (bounds.outWidth <= 0) {
            null
        } else {
            val options = BitmapFactory.Options().apply {
                inSampleSize = PhotoFilter.sampleSize(bounds.outWidth, bounds.outHeight, PhotoFilter.SEND_SIDE)
            }
            val decoded = context.contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, options) }
            decoded?.let { bitmap ->
                val scale = PhotoFilter.SEND_SIDE.toFloat() / maxOf(bitmap.width, bitmap.height)
                val fitted = if (scale < 1f) {
                    Bitmap.createScaledBitmap(bitmap, (bitmap.width * scale).toInt().coerceAtLeast(1), (bitmap.height * scale).toInt().coerceAtLeast(1), true)
                } else {
                    bitmap
                }
                ByteArrayOutputStream().also { fitted.compress(Bitmap.CompressFormat.JPEG, 85, it) }.toByteArray()
            }
        }
    } catch (e: Exception) {
        null
    }
}

/** Reads the phone's picture index. Needs the photo permission; without it everything here is empty. */
object Gallery {
    fun find(context: Context, sinceSec: Long): List<PhotoInfo> {
        val columns = arrayOf(
            MediaStore.Images.Media._ID, MediaStore.Images.Media.BUCKET_DISPLAY_NAME, MediaStore.Images.Media.DATE_ADDED,
        )
        val found = ArrayList<PhotoInfo>()
        try {
            context.contentResolver.query(
                MediaStore.Images.Media.EXTERNAL_CONTENT_URI, columns,
                "${MediaStore.Images.Media.DATE_ADDED} > ?", arrayOf(sinceSec.toString()),
                "${MediaStore.Images.Media.DATE_ADDED} DESC",
            )?.use { c ->
                while (c.moveToNext()) {
                    found.add(PhotoInfo(c.getLong(0), c.getString(1) ?: "", c.getLong(2)))
                }
            }
        } catch (e: SecurityException) {
            return emptyList()
        }
        return found
    }

    /** Album names with their picture counts, for the tracker's "pick from this phone" list. */
    fun albums(context: Context): List<Pair<String, Int>> {
        val counts = LinkedHashMap<String, Int>()
        try {
            context.contentResolver.query(
                MediaStore.Images.Media.EXTERNAL_CONTENT_URI, arrayOf(MediaStore.Images.Media.BUCKET_DISPLAY_NAME), null, null, null,
            )?.use { c ->
                while (c.moveToNext()) {
                    val name = c.getString(0) ?: continue
                    counts[name] = (counts[name] ?: 0) + 1
                }
            }
        } catch (e: SecurityException) {
            return emptyList()
        }
        return counts.entries.sortedBy { it.key.lowercase() }.map { it.key to it.value }
    }
}

/** Wakes up when a new picture appears (and as a backup every six hours with the maintenance work). */
class PhotoWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val prefs = Prefs(applicationContext)
        val outcome = try {
            PhotoSync.run(applicationContext)
        } catch (e: Exception) {
            null
        }
        // Wait for the next new picture, except when this run will be retried (the retry does it at its end).
        if (outcome != Drainer.Outcome.RETRY) watch(applicationContext, ExistingWorkPolicy.APPEND_OR_REPLACE)
        return when (outcome) {
            Drainer.Outcome.RETRY -> Result.retry()
            Drainer.Outcome.AUTH_FAILED -> {
                prefs.authFailed = true
                Setup.refresh(applicationContext)
                Result.success()
            }
            else -> Result.success()
        }
    }

    companion object {
        private fun watch(context: Context, policy: ExistingWorkPolicy) {
            val constraints = Constraints.Builder()
                .setRequiredNetworkType(NetworkType.CONNECTED)
                .addContentUriTrigger(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, true)
                .setTriggerContentUpdateDelay(10, TimeUnit.SECONDS)
                .setTriggerContentMaxDelay(1, TimeUnit.MINUTES)
                .build()
            val request = OneTimeWorkRequestBuilder<PhotoWorker>()
                .setConstraints(constraints)
                .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
                .build()
            WorkManager.getInstance(context).enqueueUniqueWork("photo-watch", policy, request)
        }

        /** Starts watching when the user allowed albums and the phone gave access; does nothing otherwise. */
        fun ensureWatching(context: Context) {
            if (Prefs(context).allowedAlbums.isNotEmpty() && PhotoSync.hasPermission(context)) watch(context, ExistingWorkPolicy.KEEP)
        }

        /** One scan right now, without waiting for a trigger. */
        fun scanNow(context: Context) {
            if (Prefs(context).allowedAlbums.isEmpty() || !PhotoSync.hasPermission(context)) return
            val request = OneTimeWorkRequestBuilder<ScanOnceWorker>()
                .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
                .build()
            WorkManager.getInstance(context).enqueueUniqueWork("photo-scan-now", ExistingWorkPolicy.REPLACE, request)
        }
    }
}

/** The same scan without re-arming the picture trigger. */
class ScanOnceWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val outcome = try {
            PhotoSync.run(applicationContext)
        } catch (e: Exception) {
            null
        }
        return if (outcome == Drainer.Outcome.RETRY) Result.retry() else Result.success()
    }
}
