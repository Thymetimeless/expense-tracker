package app.expense.notifier.ui

import android.graphics.Bitmap
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.calculatePan
import androidx.compose.foundation.gestures.calculateZoom
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.activity.compose.BackHandler
import app.expense.notifier.widget.QrCrop

/** A full page: the picked picture with a square to drag (one finger) and size (two fingers) over the QR. */
@Composable
fun QrCropDialog(picture: Bitmap, start: QrCrop?, onSave: (QrCrop) -> Unit, onCancel: () -> Unit) {
    val w = picture.width.toFloat()
    val h = picture.height.toFloat()
    val first = (start ?: QrCrop.centred(picture.width, picture.height)).toPixels(picture.width, picture.height)
    // The square in picture pixels.
    var x by remember { mutableFloatStateOf(first[0].toFloat()) }
    var y by remember { mutableFloatStateOf(first[1].toFloat()) }
    var side by remember { mutableFloatStateOf(first[2].toFloat()) }

    // A page of the app rather than a Dialog: a Dialog window got no navigation-bar inset, so Save sat under the bar.
    BackHandler(onBack = onCancel)
    Column(Modifier.fillMaxSize().background(Color.Black).safeDrawingPadding()) {
            Text(
                "Drag the square onto the QR. Drag its corner dot (or pinch) to size it. The widget shows the square; a tap on it opens the whole picture.",
                color = Color.White, fontSize = 14.sp, modifier = Modifier.padding(16.dp),
            )
            BoxWithConstraints(Modifier.weight(1f).fillMaxWidth()) {
                val boxW = constraints.maxWidth.toFloat()
                val boxH = constraints.maxHeight.toFloat()
                val k = minOf(boxW / w, boxH / h)  // picture pixels to screen pixels (ContentScale.Fit)
                val left = (boxW - w * k) / 2
                val top = (boxH - h * k) / 2
                Image(picture.asImageBitmap(), contentDescription = null, contentScale = ContentScale.Fit, modifier = Modifier.fillMaxSize())
                Canvas(
                    Modifier.fillMaxSize().pointerInput(k) {
                        val handle = 48.dp.toPx()
                        val smallest = minOf(w, h) * 0.1f
                        awaitEachGesture {
                            val down = awaitFirstDown()
                            // One finger that lands on the bottom-right corner sizes the square; elsewhere it moves it.
                            val corner = Offset(left + (x + side) * k, top + (y + side) * k)
                            val resizing = (down.position - corner).getDistance() < handle
                            do {
                                val event = awaitPointerEvent()
                                val pan = event.calculatePan() / k
                                val zoom = event.calculateZoom()
                                if (resizing && event.changes.size == 1) {
                                    side = (side + (pan.x + pan.y) / 2).coerceIn(smallest, minOf(w - x, h - y))
                                } else {
                                    side = (side * zoom).coerceIn(smallest, minOf(w, h))  // two fingers: pinch
                                    x = (x + pan.x).coerceIn(0f, w - side)
                                    y = (y + pan.y).coerceIn(0f, h - side)
                                }
                                event.changes.forEach { it.consume() }
                            } while (event.changes.any { it.pressed })
                        }
                    },
                ) {
                    val sx = left + x * k
                    val sy = top + y * k
                    val ss = side * k
                    val dim = Color.Black.copy(alpha = 0.55f)
                    drawRect(dim, Offset(0f, 0f), Size(size.width, sy))
                    drawRect(dim, Offset(0f, sy + ss), Size(size.width, size.height - sy - ss))
                    drawRect(dim, Offset(0f, sy), Size(sx, ss))
                    drawRect(dim, Offset(sx + ss, sy), Size(size.width - sx - ss, ss))
                    drawRect(Color.White, Offset(sx, sy), Size(ss, ss), style = Stroke(width = 3.dp.toPx()))
                    drawCircle(Color.White, 12.dp.toPx(), Offset(sx + ss, sy + ss))  // drag this corner to size the square
                }
            }
            Row(Modifier.fillMaxWidth().padding(16.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                AppButton("Cancel", onCancel, Modifier.weight(1f), kind = Kind.Outline)
                AppButton("Save", { onSave(QrCrop(x / w, y / h, side / w)) }, Modifier.weight(1f))
            }
    }
}
