package app.expense.notifier.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Slider
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.expense.notifier.Prefs
import app.expense.notifier.widget.ExpenseWidget
import app.expense.notifier.widget.WidgetQr
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.ui.graphics.asImageBitmap
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import app.expense.notifier.widget.WidgetThemes
import kotlinx.coroutines.launch

/** More > Widget: the home-screen widget's theme, how solid its background is, and whether amounts are hidden. */
@Composable
fun WidgetSettingsScreen(onBack: () -> Unit) {
    val context = LocalContext.current
    val prefs = remember { Prefs(context) }
    val scope = rememberCoroutineScope()
    var themeKey by remember { mutableStateOf(prefs.widgetTheme) }
    var alpha by remember { mutableIntStateOf(prefs.widgetAlpha.takeIf { it >= 0 } ?: WidgetThemes.byKey(prefs.widgetTheme).alpha) }
    var hide by remember { mutableStateOf(prefs.widgetHide) }
    fun redraw() = scope.launch { ExpenseWidget.redraw(context) }
    var qr by remember { mutableStateOf(WidgetQr.load(context, 400)) }
    var qrError by remember { mutableStateOf<String?>(null) }
    var cropping by remember { mutableStateOf<android.graphics.Bitmap?>(null) }  // the full picture while the crop page is open
    val pickQr = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        if (uri == null) return@rememberLauncherForActivityResult
        scope.launch {
            val saved = withContext(Dispatchers.IO) { runCatching { WidgetQr.saveFull(context, uri) }.getOrDefault(false) }
            qrError = if (saved) null else "That file could not be read as a picture."
            if (saved) cropping = withContext(Dispatchers.IO) { WidgetQr.loadFull(context, 1600) }
        }
    }
    cropping?.let { picture ->
        return QrCropDialog(
            picture, WidgetQr.crop(context),
            onSave = { crop ->
                cropping = null
                scope.launch {
                    withContext(Dispatchers.IO) { WidgetQr.applyCrop(context, crop) }
                    qr = WidgetQr.load(context, 400)
                    ExpenseWidget.redraw(context)
                }
            },
            onCancel = { cropping = null },
        )
    }
    val theme = WidgetThemes.byKey(themeKey)

    Column(Modifier.fillMaxSize().statusBarsPadding().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        ScreenHeader("Widget", onBack)
        Text(
            "To add it: touch and hold an empty spot on the home screen, choose Widgets, then \"Daily spending\". Changes here show on the home screen at once.",
            fontSize = 13.sp, color = Tokens.Muted,
        )
        Panel {
            Column {
                Text("Theme", fontWeight = FontWeight.SemiBold, color = Tokens.Text, modifier = Modifier.padding(bottom = 4.dp))
                WidgetThemes.all.forEach { t ->
                    Row(
                        Modifier.fillMaxWidth().heightIn(min = 52.dp).clickable(role = Role.RadioButton) {
                            themeKey = t.key
                            alpha = t.alpha  // each theme starts from its own default
                            prefs.widgetTheme = t.key
                            prefs.widgetAlpha = -1
                            redraw()
                        },
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(12.dp),
                    ) {
                        val swatch = Modifier.size(30.dp).clip(RoundedCornerShape(9.dp)).border(1.dp, Tokens.Line, RoundedCornerShape(9.dp))
                        Box(
                            if (t.background != null) swatch.background(Color(t.background))
                            else swatch.background(Brush.linearGradient(listOf(Color(0xFFE2E8F0), Color.White, Color(0xFFE2E8F0)))),
                        )
                        Text(t.label, color = Tokens.Text, modifier = Modifier.weight(1f))
                        RadioButton(selected = t.key == themeKey, onClick = null)
                    }
                }
            }
        }
        Panel {
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(
                    if (theme.background == null) "Background: none (transparent theme)" else "Background: $alpha%",
                    fontWeight = FontWeight.SemiBold, color = Tokens.Text,
                )
                Slider(
                    value = alpha.toFloat(),
                    onValueChange = { alpha = it.toInt() },
                    onValueChangeFinished = { prefs.widgetAlpha = alpha; redraw() },
                    valueRange = 0f..100f,
                    enabled = theme.background != null,
                )
                Text("Lower is more see-through. Android does not let widgets blur the wallpaper behind them.", fontSize = 13.sp, color = Tokens.Muted)
            }
        }
        Panel {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text("Receive QR", fontWeight = FontWeight.SemiBold, color = Tokens.Text)
                Text(
                    "Pick the full QR picture (with your name and account), then mark the QR square. The widget shows the square: alone on 2x2, beside today's spending on 4x3 or bigger. Tapping it opens the whole picture. It stays on this phone.",
                    fontSize = 13.sp, color = Tokens.Muted,
                )
                qr?.let {
                    Box(Modifier.size(160.dp).clip(RoundedCornerShape(12.dp)).background(Color.White).border(1.dp, Tokens.Line, RoundedCornerShape(12.dp))
                        .clickable(onClickLabel = "Show full screen") { context.startActivity(android.content.Intent(context, app.expense.notifier.QrActivity::class.java)) }.padding(8.dp)) {
                        Image(it.asImageBitmap(), contentDescription = "Receive money QR", modifier = Modifier.fillMaxSize())
                    }
                }
                qrError?.let { ErrorBox(it) }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    AppButton(if (qr == null) "Choose picture" else "Change", {
                        pickQr.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
                    }, small = true)
                    if (qr != null && WidgetQr.hasFull(context)) AppButton("Adjust", {
                        scope.launch { cropping = withContext(Dispatchers.IO) { WidgetQr.loadFull(context, 1600) } }
                    }, kind = Kind.Outline, small = true)
                    if (qr != null) AppButton("Remove", { WidgetQr.remove(context); qr = null; redraw() }, kind = Kind.Ghost, small = true)
                }
            }
        }
        Panel {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                Column(Modifier.weight(1f)) {
                    Text("Hide amounts", fontWeight = FontWeight.SemiBold, color = Tokens.Text)
                    Text("Shows ฿••• until you tap the big number. They hide again at the next refresh.", fontSize = 13.sp, color = Tokens.Muted)
                }
                Switch(checked = hide, onCheckedChange = { hide = it; prefs.widgetHide = it; redraw() })
            }
        }
    }
}
