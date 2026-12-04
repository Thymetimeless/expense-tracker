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
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.lerp
import androidx.compose.ui.input.pointer.pointerInput
import kotlinx.coroutines.launch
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
            if (full != null && crop != null) return@setContent QrPicture(full, crop)
            Box(Modifier.fillMaxSize().background(Color.White).padding(24.dp), contentAlignment = Alignment.Center) {
                if (picture == null) {
                    Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(16.dp)) {
                        Text("No QR picture yet.", color = Color(0xFF0F172A))
                        Button(onClick = {
                            startActivity(Intent(this@QrActivity, MainActivity::class.java).putExtra(MainActivity.OPEN, "widget"))
                            finish()
                        }) { Text("Choose one in Widget settings") }
                    }
                } else {
                    Image(picture.asImageBitmap(), contentDescription = "Receive money QR", contentScale = ContentScale.Fit, modifier = Modifier.fillMaxSize())
                }
            }
        }
    }
}

/** White margin kept around the QR (a fraction of its side): scanners need a light border to find the code. */
private const val QUIET = 0.06f

/**
 * Opens on the QR square filling the screen and eases out to the whole picture (name, account). A tap on the QR
 * zooms back in to the square alone, 1:1 across the screen on black; another tap goes back to the whole picture.
 */
@Composable
private fun QrPicture(picture: Bitmap, crop: QrCrop) {
    val zoom = remember { Animatable(1f) }  // 1: the QR square fills the screen; 0: the whole picture
    val dark = remember { Animatable(0f) }  // 1: everything but the QR square is black
    var qrOnly by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(Unit) { zoom.animateTo(0f, tween(durationMillis = 700, delayMillis = 250, easing = FastOutSlowInEasing)) }
    fun show(qr: Boolean) {
        qrOnly = qr
        val target = if (qr) 1f else 0f
        scope.launch { zoom.animateTo(target, tween(450, easing = FastOutSlowInEasing)) }
        scope.launch { dark.animateTo(target, tween(450)) }
    }
    Box(Modifier.fillMaxSize().background(lerp(Color.White, Color.Black, dark.value)).padding(24.dp)) {
        BoxWithConstraints(Modifier.fillMaxSize()) {
            val boxW = constraints.maxWidth.toFloat()
            val boxH = constraints.maxHeight.toFloat()
            val k = minOf(boxW / picture.width, boxH / picture.height)  // how ContentScale.Fit draws the picture
            val (left, top, side) = crop.toPixels(picture.width, picture.height).toList()
            // The square's centre on screen when the whole picture shows; zoomed in, it (with its margin) fills the width.
            val cx = (boxW - picture.width * k) / 2 + (left + side / 2f) * k
            val cy = (boxH - picture.height * k) / 2 + (top + side / 2f) * k
            val zoomed = minOf(boxW, boxH) / (side * k * (1 + 2 * QUIET))
            fun scale() = 1f + (zoomed - 1f) * zoom.value
            // Where the square is now: scaling is around the box centre, and the square's centre moves there as it zooms.
            fun squareCentre() = Offset(boxW / 2 + (cx - boxW / 2) * scale() * (1 - zoom.value), boxH / 2 + (cy - boxH / 2) * scale() * (1 - zoom.value))
            Image(
                picture.asImageBitmap(), contentDescription = "Receive money QR", contentScale = ContentScale.Fit,
                modifier = Modifier.fillMaxSize().graphicsLayer {
                    val s = scale()
                    scaleX = s
                    scaleY = s
                    translationX = (boxW / 2 - cx) * s * zoom.value
                    translationY = (boxH / 2 - cy) * s * zoom.value
                }.pointerInput(Unit) {
                    detectTapGestures { at ->
                        if (qrOnly) return@detectTapGestures show(false)
                        val half = side * k * scale() / 2
                        val c = squareCentre()
                        if (kotlin.math.abs(at.x - c.x) <= half && kotlin.math.abs(at.y - c.y) <= half) show(true)
                    }
                },
            )
            // Black outside the QR square and its white margin, faded in with the zoom.
            Canvas(Modifier.fillMaxSize()) {
                if (dark.value <= 0f) return@Canvas
                val c = squareCentre()
                val half = side * k * (1 + 2 * QUIET) * scale() / 2
                val black = Color.Black.copy(alpha = dark.value)
                val l = c.x - half
                val t = c.y - half
                val r = c.x + half
                val b = c.y + half
                drawRect(black, Offset(0f, 0f), Size(size.width, t))
                drawRect(black, Offset(0f, b), Size(size.width, size.height - b))
                drawRect(black, Offset(0f, t), Size(l, b - t))
                drawRect(black, Offset(r, t), Size(size.width - r, b - t))
            }
        }
    }
}
