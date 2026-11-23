package app.expense.notifier

import android.content.Intent
import android.graphics.Bitmap
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.unit.dp
import app.expense.notifier.widget.QrCrop
import app.expense.notifier.widget.WidgetQr

/**
 * The receive-money QR full screen on white, at full brightness so another phone can scan it. Needs no sign-in.
 * It opens on the QR square (as on the widget) and zooms out to the whole picture with the name and account.
 */
class QrActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // No system slide-in: it would hide the zoom-out, which is this page's own opening animation.
        @Suppress("DEPRECATION")
        if (android.os.Build.VERSION.SDK_INT >= 34) overrideActivityTransition(OVERRIDE_TRANSITION_OPEN, 0, 0) else overridePendingTransition(0, 0)
        window.attributes = window.attributes.apply { screenBrightness = 1f }
        val full = WidgetQr.loadFull(this, 1600)
        val crop = WidgetQr.crop(this)
        val picture = full ?: WidgetQr.load(this, 1200)  // a QR set before the crop page existed has no full picture
        setContent {
            Box(Modifier.fillMaxSize().background(Color.White).padding(24.dp), contentAlignment = Alignment.Center) {
                when {
                    picture == null -> Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(16.dp)) {
                        Text("No QR picture yet.", color = Color(0xFF0F172A))
                        Button(onClick = {
                            startActivity(Intent(this@QrActivity, MainActivity::class.java).putExtra(MainActivity.OPEN, "widget"))
                            finish()
                        }) { Text("Choose one in Widget settings") }
                    }
                    full != null && crop != null -> ZoomOut(full, crop)
                    else -> Image(picture.asImageBitmap(), contentDescription = "Receive money QR", contentScale = ContentScale.Fit, modifier = Modifier.fillMaxSize())
                }
            }
        }
    }
}

/** Starts with the QR square filling the screen, then eases out to the whole picture. */
@Composable
private fun ZoomOut(picture: Bitmap, crop: QrCrop) {
    val progress = remember { Animatable(0f) }
    LaunchedEffect(Unit) { progress.animateTo(1f, tween(durationMillis = 700, delayMillis = 250, easing = FastOutSlowInEasing)) }
    BoxWithConstraints(Modifier.fillMaxSize()) {
        val boxW = constraints.maxWidth.toFloat()
        val boxH = constraints.maxHeight.toFloat()
        val k = minOf(boxW / picture.width, boxH / picture.height)  // how ContentScale.Fit draws the picture
        val (left, top, side) = crop.toPixels(picture.width, picture.height).toList()
        // The square's centre and size on screen at the end; at the start it is scaled to fill the width, centred.
        val cx = (boxW - picture.width * k) / 2 + (left + side / 2f) * k
        val cy = (boxH - picture.height * k) / 2 + (top + side / 2f) * k
        val startScale = minOf(boxW, boxH) / (side * k)
        Image(
            picture.asImageBitmap(), contentDescription = "Receive money QR", contentScale = ContentScale.Fit,
            modifier = Modifier.fillMaxSize().graphicsLayer {
                val p = progress.value
                val scale = startScale + (1f - startScale) * p
                scaleX = scale
                scaleY = scale
                // Scaling happens around the box centre; move the square's centre there, less and less as p grows.
                translationX = (boxW / 2 - cx) * scale * (1f - p)
                translationY = (boxH / 2 - cy) * scale * (1f - p)
            },
        )
    }
}
