package app.expense.notifier.ui

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Matrix
import android.media.ExifInterface
import android.net.Uri
import app.expense.notifier.PhotoFilter
import java.io.ByteArrayOutputStream

/** Makes a picked or photographed receipt small enough to send: upright, longest side at most [SIDE] pixels, JPEG. */
object ImagePrep {
    const val SIDE = 2000

    /** The picture at [uri] as JPEG bytes, or null when it cannot be read as a picture. */
    fun jpeg(context: Context, uri: Uri): ByteArray? = try {
        val resolver = context.contentResolver
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        resolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, bounds) }
        if (bounds.outWidth <= 0) {
            null
        } else {
            val options = BitmapFactory.Options().apply { inSampleSize = PhotoFilter.sampleSize(bounds.outWidth, bounds.outHeight, SIDE) }
            val decoded = resolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, options) }
            val rotation = resolver.openInputStream(uri)?.use { degrees(ExifInterface(it).getAttributeInt(ExifInterface.TAG_ORIENTATION, ExifInterface.ORIENTATION_NORMAL)) } ?: 0
            decoded?.let { bitmap ->
                val scale = SIDE.toFloat() / maxOf(bitmap.width, bitmap.height)
                val matrix = Matrix().apply {
                    if (scale < 1f) postScale(scale, scale)
                    if (rotation != 0) postRotate(rotation.toFloat())
                }
                val fitted = if (matrix.isIdentity) bitmap else Bitmap.createBitmap(bitmap, 0, 0, bitmap.width, bitmap.height, matrix, true)
                ByteArrayOutputStream().also { fitted.compress(Bitmap.CompressFormat.JPEG, 88, it) }.toByteArray()
            }
        }
    } catch (e: Exception) {
        null
    }

    /** Degrees to turn a picture so it is upright, from its EXIF orientation. Pure, so it is unit tested. */
    fun degrees(orientation: Int): Int = when (orientation) {
        ExifInterface.ORIENTATION_ROTATE_90 -> 90
        ExifInterface.ORIENTATION_ROTATE_180 -> 180
        ExifInterface.ORIENTATION_ROTATE_270 -> 270
        else -> 0
    }
}
