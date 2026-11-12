package app.expense.notifier

import android.media.ExifInterface
import app.expense.notifier.ui.ImagePrep
import org.junit.Assert.assertEquals
import org.junit.Test

class ImagePrepTest {
    @Test
    fun exifOrientationBecomesTurnDegrees() {
        assertEquals(0, ImagePrep.degrees(ExifInterface.ORIENTATION_NORMAL))
        assertEquals(90, ImagePrep.degrees(ExifInterface.ORIENTATION_ROTATE_90))
        assertEquals(180, ImagePrep.degrees(ExifInterface.ORIENTATION_ROTATE_180))
        assertEquals(270, ImagePrep.degrees(ExifInterface.ORIENTATION_ROTATE_270))
        assertEquals(0, ImagePrep.degrees(ExifInterface.ORIENTATION_UNDEFINED))
    }
}
