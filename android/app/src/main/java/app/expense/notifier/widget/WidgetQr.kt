package app.expense.notifier.widget

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import java.io.File

/** The owner's receive-money QR picture, kept only in the app's private files (never sent to the server). */
object WidgetQr {
    private const val MAX_PX = 800

    private fun file(context: Context) = File(context.filesDir, "widget_qr.png")

    fun exists(context: Context): Boolean = file(context).exists()

    fun remove(context: Context) {
        file(context).delete()
    }

    /** Copies the picked picture, scaled down to at most 800 px. False when it cannot be read as an image. */
    fun save(context: Context, uri: Uri): Boolean {
        val resolver = context.contentResolver
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        resolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, bounds) }  // bounds only: always returns null
        if (bounds.outWidth <= 0) return false
        val options = BitmapFactory.Options().apply { inSampleSize = sampleSize(bounds.outWidth, bounds.outHeight, MAX_PX) }
        val decoded = resolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, options) } ?: return false
        val scale = minOf(1f, MAX_PX.toFloat() / maxOf(decoded.width, decoded.height))
        val bitmap = if (scale < 1f) Bitmap.createScaledBitmap(decoded, (decoded.width * scale).toInt(), (decoded.height * scale).toInt(), true) else decoded
        file(context).outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
        return true
    }

    /** The picture decoded to about [maxPx] on its long side (a widget may only hold a small bitmap), or null. */
    fun load(context: Context, maxPx: Int): Bitmap? {
        val f = file(context)
        if (!f.exists()) return null
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(f.path, bounds)
        return BitmapFactory.decodeFile(f.path, BitmapFactory.Options().apply { inSampleSize = sampleSize(bounds.outWidth, bounds.outHeight, maxPx) })
    }

    /** The power-of-two step that keeps the decoded long side at or above [target]. */
    fun sampleSize(width: Int, height: Int, target: Int): Int {
        var sample = 1
        while (maxOf(width, height) / (sample * 2) >= target.coerceAtLeast(1)) sample *= 2
        return sample
    }
}
