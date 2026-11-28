package app.expense.notifier.widget

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.intPreferencesKey
import androidx.datastore.preferences.core.longPreferencesKey
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.glance.ColorFilter
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.Image
import androidx.glance.ImageProvider
import androidx.glance.LocalContext
import androidx.glance.LocalSize
import androidx.glance.action.ActionParameters
import androidx.glance.action.actionParametersOf
import androidx.glance.action.actionStartActivity
import androidx.glance.action.clickable
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetManager
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.SizeMode
import androidx.glance.appwidget.action.ActionCallback
import androidx.glance.appwidget.action.actionRunCallback
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.provideContent
import androidx.glance.appwidget.state.updateAppWidgetState
import androidx.glance.background
import androidx.glance.currentState
import androidx.glance.layout.Alignment
import androidx.glance.layout.Box
import androidx.glance.layout.Column
import androidx.glance.layout.ContentScale
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.layout.size
import androidx.glance.layout.width
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import androidx.glance.unit.ColorProvider
import app.expense.notifier.MainActivity
import app.expense.notifier.Prefs
import app.expense.notifier.QrActivity
import app.expense.notifier.R

/** Per-widget state: the day the user tapped, whether hidden amounts are showing, and a counter that forces a redraw. */
private val PICKED = stringPreferencesKey("picked")
private val PICKED_AT = longPreferencesKey("picked_at")
private val REVEALED = booleanPreferencesKey("revealed")
private val REV = intPreferencesKey("rev")
private val DAY = ActionParameters.Key<String>("day")

/** Opens a screen of the app: MainActivity reads this extra (see MainActivity.OPEN). */
private val OPEN = ActionParameters.Key<String>(MainActivity.OPEN)

private val PAD = 12.dp
private val GAP = 4.dp

/**
 * The home-screen widget (layout 4 of the drafts): what was spent today in big type, Review and + at the top right,
 * the day's category bar, and the last 7 days as square tiles. Tapping a tile shows that day on the widget itself.
 */
class ExpenseWidget : GlanceAppWidget() {
    override val sizeMode = SizeMode.Exact

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        provideContent { Content() }
    }

    companion object {
        /** Draws every placed widget again from what is stored (settings changed, or new data arrived). */
        suspend fun redraw(context: Context, hideAgain: Boolean = false, backToToday: Boolean = false) {
            val ids = GlanceAppWidgetManager(context).getGlanceIds(ExpenseWidget::class.java)
            for (id in ids) {
                updateAppWidgetState(context, id) {
                    it[REV] = (it[REV] ?: 0) + 1
                    if (hideAgain) it[REVEALED] = false
                    if (backToToday) it.remove(PICKED)
                }
                ExpenseWidget().update(context, id)
            }
        }

        suspend fun isPlaced(context: Context): Boolean =
            GlanceAppWidgetManager(context).getGlanceIds(ExpenseWidget::class.java).isNotEmpty()
    }
}

class ExpenseWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = ExpenseWidget()

    override fun onUpdate(context: Context, appWidgetManager: android.appwidget.AppWidgetManager, appWidgetIds: IntArray) {
        super.onUpdate(context, appWidgetManager, appWidgetIds)
        WidgetWorker.schedule(context)
        WidgetWorker.refreshNow(context)
    }

    override fun onDisabled(context: Context) {
        super.onDisabled(context)
        WidgetWorker.cancel(context)  // the last widget was removed: stop asking the server
    }
}

/** A tapped tile shows that day on the widget (a second tap on it opens the day in the app, see DayTile). */
class PickDay : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        val day = parameters[DAY] ?: return
        updateAppWidgetState(context, glanceId) {
            it[PICKED] = day
            it[PICKED_AT] = System.currentTimeMillis()
        }
        WidgetWorker.backToTodayLater(context)
        ExpenseWidget().update(context, glanceId)
    }
}

/** With "hide amounts" on, tapping the big number shows or hides them. */
class ToggleAmounts : ActionCallback {
    override suspend fun onAction(context: Context, glanceId: GlanceId, parameters: ActionParameters) {
        updateAppWidgetState(context, glanceId) { it[REVEALED] = !(it[REVEALED] ?: false) }
        ExpenseWidget().update(context, glanceId)
    }
}

private fun color(argb: Int) = ColorProvider(Color(argb))

private fun style(argb: Int, size: Int, bold: Boolean = false) =
    TextStyle(color = color(argb), fontSize = size.sp, fontWeight = if (bold) FontWeight.Bold else FontWeight.Normal)

@Composable
private fun Content() {
    val context = LocalContext.current
    val state = currentState<Preferences>()
    state[REV]  // read so a redraw recomposes and picks up the stored data and settings below
    val prefs = Prefs(context)
    val theme = WidgetThemes.resolve(context, prefs.widgetTheme)
    val alpha = prefs.widgetAlpha.takeIf { it >= 0 } ?: theme.alpha
    var root = GlanceModifier.fillMaxSize().cornerRadius(24.dp)
    // A widget with no background gets One UI's own white card, so the see-through themes set an invisible one.
    root = root.background(Color(theme.background?.let { WidgetThemes.withAlpha(it, alpha) } ?: 0x01000000))
    val data = WidgetData.parse(prefs.widgetData)
    val size = LocalSize.current  // One UI may shrink the drawn widget (hsResizeRatio), but it lays it out at this size
    val layout = layoutFor(size.width.value, size.height.value, WidgetQr.exists(context))
    val hidden = prefs.widgetHide && state[REVEALED] != true
    val picked = freshPick(state[PICKED], state[PICKED_AT], System.currentTimeMillis())  // stale picks show today

    Box(root.padding(PAD)) {
        when {
            layout == WidgetLayout.QR_ONLY -> Box(GlanceModifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                QrBox(minOf(size.width, size.height) - PAD * 2)  // the QR needs no spending data
            }
            data == null -> Message(theme, if (prefs.authFailed) "Sign in to the app to see your spending." else "Open the app once to load your spending.")
            prefs.authFailed -> Message(theme, "Signed out. Open the app and sign in again.")
            layout == WidgetLayout.TODAY_ONLY -> Column(GlanceModifier.fillMaxSize(), verticalAlignment = Alignment.CenterVertically) {
                Amount(data, data.shown(null), theme, hidden, prefs.widgetHide)
            }
            layout == WidgetLayout.QR_AND_SPENDING -> QrAndSpending(data, theme, picked, hidden, prefs.widgetHide)
            else -> Spending(data, theme, picked, hidden, prefs.widgetHide)
        }
    }
}

@Composable
private fun Message(theme: WidgetTheme, text: String) {
    Column(GlanceModifier.fillMaxSize().clickable(actionStartActivity<MainActivity>()), verticalAlignment = Alignment.CenterVertically) {
        Text("Daily spending", style = style(theme.muted, 12))
        Text(text, style = style(theme.text, 14, bold = true))
    }
}

/** The receive-money QR on a white square (readable on every theme); a tap opens it full screen. */
@Composable
private fun QrBox(side: Dp) {
    val context = LocalContext.current
    val px = (side.value * context.resources.displayMetrics.density).toInt()
    val bitmap = WidgetQr.load(context, px) ?: return
    Box(
        GlanceModifier.size(side).cornerRadius(12.dp).background(Color.White).padding(6.dp)
            .clickable(actionStartActivity<QrActivity>()),
        contentAlignment = Alignment.Center,
    ) {
        Image(ImageProvider(bitmap), contentDescription = "Receive money QR", modifier = GlanceModifier.fillMaxSize(), contentScale = ContentScale.Fit)
    }
}

/** The day label and the big amount; with "hide amounts" a tap reveals them, otherwise it opens the app. */
@Composable
private fun Amount(data: WidgetData, day: WidgetDay, theme: WidgetTheme, hidden: Boolean, canHide: Boolean, modifier: GlanceModifier = GlanceModifier) {
    Column(modifier.clickable(if (canHide) actionRunCallback<ToggleAmounts>() else actionStartActivity<MainActivity>())) {
        Text(WidgetFormat.label(day.date, data.today), style = style(theme.muted, 12), maxLines = 1)
        Text(if (hidden) "฿•••" else WidgetFormat.big(day.total), style = style(theme.text, 28, bold = true), maxLines = 1)
    }
}

/** Review (with the waiting count) and +. */
@Composable
private fun Buttons(data: WidgetData, theme: WidgetTheme) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Row(
            GlanceModifier.height(36.dp).cornerRadius(12.dp).background(Color(theme.reviewBg)).padding(horizontal = 12.dp)
                .clickable(actionStartActivity<MainActivity>(actionParametersOf(OPEN to "review"))),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text("Review", style = style(theme.reviewText, 13, bold = true))
            if (data.pendingCount > 0) {
                Spacer(GlanceModifier.width(6.dp))
                Box(
                    GlanceModifier.height(20.dp).cornerRadius(10.dp).background(Color(theme.badge)).padding(horizontal = 6.dp),
                    contentAlignment = Alignment.Center,
                ) { Text(if (data.pendingCount > 99) "99+" else data.pendingCount.toString(), style = style(theme.badgeText, 11, bold = true)) }
            }
        }
        Spacer(GlanceModifier.width(8.dp))
        Box(
            GlanceModifier.size(36.dp).cornerRadius(12.dp).background(Color(theme.plus))
                .clickable(actionStartActivity<MainActivity>(actionParametersOf(OPEN to "add"))),
            contentAlignment = Alignment.Center,
        ) {
            Image(ImageProvider(R.drawable.widget_plus), contentDescription = "Add an entry", modifier = GlanceModifier.size(18.dp), colorFilter = ColorFilter.tint(color(theme.plusIcon)))
        }
    }
}

/** The 4x2 layout: amount and buttons on one line, then the bar and the 7 days. */
@Composable
private fun Spending(data: WidgetData, theme: WidgetTheme, picked: String?, hidden: Boolean, canHide: Boolean) {
    val day = data.shown(picked)
    Column(GlanceModifier.fillMaxSize()) {
        Row(GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.Top) {
            Amount(data, day, theme, hidden, canHide, GlanceModifier.defaultWeight())
            Buttons(data, theme)
        }
        BarAndDays(data, day, theme, hidden, showNames = LocalSize.current.height >= 175.dp)  // 4x2 has no room for names
    }
}

/** 4x3 and taller: the QR top-left with the amount and buttons beside it, then the bar and the 7 days. */
@Composable
private fun QrAndSpending(data: WidgetData, theme: WidgetTheme, picked: String?, hidden: Boolean, canHide: Boolean) {
    val size = LocalSize.current
    val day = data.shown(picked)
    val inner = size.width - PAD * 2
    val tile = (inner - GAP * 6) / 7
    // What is left above the bar (6 + 12 dp) and the tiles (6 dp + one tile), never more than half the width.
    val qr = minOf(size.height - PAD * 2 - 30.dp - tile - 8.dp, inner / 2).coerceAtLeast(60.dp)
    Column(GlanceModifier.fillMaxSize()) {
        Row(GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.Top) {
            QrBox(qr)
            Spacer(GlanceModifier.width(12.dp))
            Column(GlanceModifier.defaultWeight()) {
                Amount(data, day, theme, hidden, canHide)
                Spacer(GlanceModifier.height(10.dp))
                Buttons(data, theme)
            }
        }
        BarAndDays(data, day, theme, hidden, showNames = false)
    }
}

/** The day's spending split by category (grey = no category), optionally its names, then the last 7 days as squares. */
@Composable
private fun BarAndDays(data: WidgetData, day: WidgetDay, theme: WidgetTheme, hidden: Boolean, showNames: Boolean) {
    val context = LocalContext.current
    val inner = LocalSize.current.width - PAD * 2
    val tile = (inner - GAP * 6) / 7  // always 7 squares across, however narrow the widget
    Spacer(GlanceModifier.height(6.dp))
    val barHeight = 12.dp
    // A tap on the bar opens this day's categories in the app.
    val openBar = GlanceModifier.fillMaxWidth().height(barHeight).clickable(actionStartActivity<MainActivity>(actionParametersOf(OPEN to "daybar/${day.date}")))
    if (day.parts.isEmpty() || day.total <= 0) {
        Box(openBar.cornerRadius(6.dp).background(Color(theme.day))) {}
    } else {
        val density = context.resources.displayMetrics.density
        Image(
            ImageProvider(barBitmap(day.parts, (inner.value * density).toInt(), (barHeight.value * density).toInt(), (2 * density).toInt())),
            contentDescription = day.parts.joinToString { it.name },
            modifier = openBar,
            contentScale = ContentScale.FillBounds,
        )
    }
    if (showNames) {
        Spacer(GlanceModifier.height(4.dp))
        Row(GlanceModifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            day.parts.take(4).forEach { part ->  // one child per name: Glance keeps only 10 children in a Row
                Row(GlanceModifier.padding(end = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                    Box(GlanceModifier.size(8.dp).cornerRadius(2.dp).background(Color(part.color))) {}
                    Spacer(GlanceModifier.width(4.dp))
                    Text(part.name.replaceFirstChar { it.uppercase() }, style = style(theme.muted, 11), maxLines = 1)
                }
            }
        }
    }
    Spacer(GlanceModifier.height(6.dp))
    // Glance drops any child of a Row after the 10th, so the gap lives inside each tile instead of in 6 spacers.
    Row(GlanceModifier.fillMaxWidth()) {
        data.days.forEach { d ->
            Box(GlanceModifier.defaultWeight().padding(horizontal = GAP / 2)) { DayTile(d, data.today, day.date, theme, tile, hidden) }
        }
    }
}

@Composable
private fun DayTile(d: WidgetDay, today: String, shown: String, theme: WidgetTheme, side: Dp, hidden: Boolean) {
    val isToday = d.date == today
    val fill = when {
        isToday -> theme.today
        d.date == shown -> theme.picked
        else -> theme.day
    }
    Box(
        GlanceModifier.fillMaxWidth().height(side).cornerRadius(11.dp).background(Color(fill)).clickable(
            // The day already shown opens in the app (a direct start: a callback could not open an activity reliably);
            // any other day is shown on the widget first.
            if (d.date == shown) actionStartActivity<MainActivity>(actionParametersOf(OPEN to "day/${d.date}"))
            else actionRunCallback<PickDay>(actionParametersOf(DAY to d.date)),
        ),
        contentAlignment = Alignment.Center,
    ) {
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            Text(WidgetFormat.dayName(d.date), style = style(if (isToday) theme.text else theme.muted, 10, bold = isToday), maxLines = 1)
            Text(if (hidden) "•••" else WidgetFormat.tile(d.total), style = style(theme.text, if (side >= 36.dp) 12 else 11, bold = true), maxLines = 1)
        }
    }
}

/** The category bar as a picture: widgets cannot size boxes by weight, so the segments are drawn. */
private fun barBitmap(parts: List<DayPart>, width: Int, height: Int, gap: Int): Bitmap {
    val w = width.coerceAtLeast(20)
    val h = height.coerceAtLeast(4)
    val bitmap = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
    val canvas = Canvas(bitmap)
    canvas.clipPath(Path().apply { addRoundRect(RectF(0f, 0f, w.toFloat(), h.toFloat()), h / 2f, h / 2f, Path.Direction.CW) })
    val shown = parts.filter { it.total > 0 }
    val total = shown.sumOf { it.total }.toFloat()
    val usable = w - gap * (shown.size - 1).coerceAtLeast(0)
    val paint = Paint(Paint.ANTI_ALIAS_FLAG)
    var x = 0f
    shown.forEach { part ->
        val segment = usable * part.total / total
        paint.color = part.color
        canvas.drawRect(x, 0f, x + segment, h.toFloat(), paint)
        x += segment + gap
    }
    return bitmap
}
