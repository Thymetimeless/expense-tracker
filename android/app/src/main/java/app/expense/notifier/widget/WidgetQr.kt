package app.expense.notifier.widget

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import java.io.File

/** Where the QR square sits in the full picture: [x] and [size] as fractions of its width, [y] of its height. */
data class QrCrop(val x: Float, val y: Float, val size: Float) {
    /** The square in pixels of a [width] x [height] picture, kept inside it: left, top, side. */
    fun toPixels(width: Int, height: Int): IntArray {
        val side = (size * width).toInt().coerceIn(1, minOf(width, height))
        val left = (x * width).toInt().coerceIn(0, width - side)
        val top = (y * height).toInt().coerceIn(0, height - side)
        return intArrayOf(left, top, side)
    }

    override fun toString() = "$x,$y,$size"

    companion object {
        fun parse(text: String?): QrCrop? = text?.split(",")?.mapNotNull { it.toFloatOrNull() }?.takeIf { it.size == 3 }?.let { QrCrop(it[0], it[1], it[2]) }

        /** A centred square over 60% of the shorter side: the starting point before the owner moves it. */
        fun centred(width: Int, height: Int): QrCrop {
            val side = minOf(width, height) * 0.6f
            return QrCrop((width - side) / 2f / width, (height - side) / 2f / height, side / width)
        }
    }
}

/**
 * The owner's receive-money QR, kept only in the app's private files (never sent to the server): the full picture
 * (with the name and account, shown full screen), the square cropped from it (shown on the widget) and where that
 * square sits, so the full-screen page can zoom out from the QR to the whole picture.
 */
object WidgetQr {
    private const val FULL_PX = 1600
    private const val PREVIEW_PX = 800

    private fun preview(context: Context) = File(context.filesDir, "widget_qr.png")
    private fun full(context: Context) = File(context.filesDir, "widget_qr_full.png")
    private fun cropFile(context: Context) = File(context.filesDir, "widget_qr_crop.txt")

    fun exists(context: Context): Boolean = preview(context).exists()

    fun hasFull(context: Context): Boolean = full(context).exists()

    fun crop(context: Context): QrCrop? = cropFile(context).takeIf { it.exists() }?.let { QrCrop.parse(it.readText()) }

    fun remove(context: Context) {
        preview(context).delete()
        full(context).delete()
        cropFile(context).delete()
    }

    /** Copies the picked picture (scaled down to 1600 px) as the full picture. False when it cannot be read as an image. */
    fun saveFull(context: Context, uri: Uri): Boolean {
        val resolver = context.contentResolver
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        resolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, bounds) }  // bounds only: always returns null
        if (bounds.outWidth <= 0) return false
        val options = BitmapFactory.Options().apply { inSampleSize = sampleSize(bounds.outWidth, bounds.outHeight, FULL_PX) }
        val decoded = resolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, options) } ?: return false
        write(full(context), shrink(decoded, FULL_PX))
        return true
    }

    /** Cuts the square out of the full picture for the widget and remembers where it was. */
    fun applyCrop(context: Context, crop: QrCrop): Boolean {
        val picture = BitmapFactory.decodeFile(full(context).path) ?: return false
        val (left, top, side) = crop.toPixels(picture.width, picture.height).toList()
        write(preview(context), shrink(Bitmap.createBitmap(picture, left, top, side, side), PREVIEW_PX))
        cropFile(context).writeText(crop.toString())
        return true
    }

    /** The widget's square, decoded to about [maxPx] (a widget may only hold a small bitmap), or null. */
    fun load(context: Context, maxPx: Int): Bitmap? = decode(preview(context), maxPx)

    fun loadFull(context: Context, maxPx: Int): Bitmap? = decode(full(context), maxPx)

    private fun decode(f: File, maxPx: Int): Bitmap? {
        if (!f.exists()) return null
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(f.path, bounds)
        return BitmapFactory.decodeFile(f.path, BitmapFactory.Options().apply { inSampleSize = sampleSize(bounds.outWidth, bounds.outHeight, maxPx) })
    }

    private fun shrink(bitmap: Bitmap, maxPx: Int): Bitmap {
        val scale = minOf(1f, maxPx.toFloat() / maxOf(bitmap.width, bitmap.height))
        return if (scale < 1f) Bitmap.createScaledBitmap(bitmap, (bitmap.width * scale).toInt(), (bitmap.height * scale).toInt(), true) else bitmap
    }

    private fun write(f: File, bitmap: Bitmap) = f.outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }

    /** The power-of-two step that keeps the decoded long side at or above [target]. */
    fun sampleSize(width: Int, height: Int, target: Int): Int {
        var sample = 1
        while (maxOf(width, height) / (sample * 2) >= target.coerceAtLeast(1)) sample *= 2
        return sample
    }
}
