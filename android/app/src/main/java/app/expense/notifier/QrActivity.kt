package app.expense.notifier

import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.Text
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.unit.dp
import app.expense.notifier.widget.WidgetQr

/** The receive-money QR full screen on white, at full brightness so another phone can scan it. Needs no sign-in. */
class QrActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.attributes = window.attributes.apply { screenBrightness = 1f }
        val bitmap = WidgetQr.load(this, 1200)
        setContent {
            Box(Modifier.fillMaxSize().background(Color.White).padding(24.dp), contentAlignment = Alignment.Center) {
                if (bitmap != null) {
                    Image(bitmap.asImageBitmap(), contentDescription = "Receive money QR", contentScale = ContentScale.Fit, modifier = Modifier.fillMaxSize())
                } else {
                    Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(16.dp)) {
                        Text("No QR picture yet.", color = Color(0xFF0F172A))
                        Button(onClick = {
                            startActivity(Intent(this@QrActivity, MainActivity::class.java).putExtra(MainActivity.OPEN, "widget"))
                            finish()
                        }) { Text("Choose one in Widget settings") }
                    }
                }
            }
        }
    }
}
