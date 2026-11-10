package app.expense.notifier.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.expense.notifier.api.ApiClient
import app.expense.notifier.api.ApiException
import app.expense.notifier.api.CategoryGroup
import app.expense.notifier.api.Entry

// ---- loading ------------------------------------------------------------------------------------

sealed interface Load<out T> {
    data object Loading : Load<Nothing>
    data class Failed(val message: String) : Load<Nothing>
    data class Ready<T>(val value: T) : Load<T>
}

class Loader<T> {
    var state: Load<T> by mutableStateOf(Load.Loading)
    internal var tick by mutableIntStateOf(0)

    fun reload() {
        tick++
    }
}

/**
 * Loads [block] from the server when the screen opens, when [key] changes, when something was changed anywhere
 * ([AppViewModel.dataVersion]) and on [Loader.reload]. Earlier data stays on screen while it refreshes.
 */
@Composable
fun <T> rememberLoader(vm: AppViewModel, key: Any?, block: ApiClient.() -> T): Loader<T> {
    val loader = remember(key) { Loader<T>() }
    val version = vm.dataVersion
    LaunchedEffect(key, version, loader.tick) {
        if (loader.state !is Load.Ready) loader.state = Load.Loading
        loader.state = try {
            Load.Ready(vm.call(block))
        } catch (e: ApiException) {
            Load.Failed(e.message.orEmpty())
        }
    }
    return loader
}

/** Shows a spinner, an error with Try again, or [content] with the loaded value. */
@Composable
fun <T> LoadView(loader: Loader<T>, content: @Composable (T) -> Unit) {
    when (val s = loader.state) {
        Load.Loading -> Box(Modifier.fillMaxWidth().padding(48.dp), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
        is Load.Failed -> ErrorBox(s.message, onRetry = loader::reload)
        is Load.Ready -> content(s.value)
    }
}

// ---- building blocks ------------------------------------------------------------------------------

@Composable
fun Panel(modifier: Modifier = Modifier, padding: Int = 16, content: @Composable () -> Unit) {
    Surface(modifier = modifier.fillMaxWidth(), shape = RoundedCornerShape(16.dp), color = Tokens.Card, border = BorderStroke(1.dp, Tokens.Line)) {
        Box(Modifier.padding(padding.dp)) { content() }
    }
}

@Composable
fun ErrorBox(message: String, onRetry: (() -> Unit)? = null) {
    Surface(modifier = Modifier.fillMaxWidth(), shape = RoundedCornerShape(12.dp), color = Tokens.Card, border = BorderStroke(1.dp, Tokens.Out)) {
        Column(Modifier.padding(12.dp)) {
            Text(message, color = Tokens.Out)
            if (onRetry != null) TextButton(onClick = onRetry, modifier = Modifier.heightIn(min = 44.dp)) { Text("Try again") }
        }
    }
}

@Composable
fun Banner(text: String, modifier: Modifier = Modifier) {
    Surface(modifier = modifier.fillMaxWidth(), shape = RoundedCornerShape(12.dp), color = Tokens.WarnSoft) {
        Text(text, color = Tokens.Warn, fontSize = 14.sp, fontWeight = FontWeight.Medium, modifier = Modifier.padding(horizontal = 16.dp, vertical = 12.dp))
    }
}

@Composable
fun Badge(text: String, bg: Color = Tokens.Soft, fg: Color = Tokens.Muted) {
    Text(
        text, color = fg, fontSize = 12.sp, fontWeight = FontWeight.SemiBold,
        modifier = Modifier.background(bg, RoundedCornerShape(50)).padding(horizontal = 8.dp, vertical = 1.dp),
    )
}

enum class Kind { Primary, Outline, Ghost, Danger }

@Composable
fun AppButton(text: String, onClick: () -> Unit, modifier: Modifier = Modifier, kind: Kind = Kind.Primary, enabled: Boolean = true, small: Boolean = false) {
    val min = if (small) 40.dp else 48.dp
    val shape = RoundedCornerShape(if (small) 10.dp else 12.dp)
    val padding = if (small) PaddingValues(horizontal = 12.dp) else ButtonDefaults.ContentPadding
    val mod = modifier.heightIn(min = min)
    when (kind) {
        Kind.Primary -> Button(onClick, mod, enabled, shape = shape, contentPadding = padding) { Text(text, fontWeight = FontWeight.Medium) }
        Kind.Outline -> OutlinedButton(onClick, mod, enabled, shape = shape, contentPadding = padding, border = BorderStroke(1.dp, Tokens.Accent)) {
            Text(text, color = Tokens.Accent, fontWeight = FontWeight.Medium)
        }
        Kind.Ghost -> TextButton(onClick, mod, enabled, shape = shape, contentPadding = padding) { Text(text, color = Tokens.Muted, fontWeight = FontWeight.Medium) }
        Kind.Danger -> TextButton(onClick, mod, enabled, shape = shape, contentPadding = padding) { Text(text, color = Tokens.Out, fontWeight = FontWeight.Medium) }
    }
}

@Composable
fun PillLink(text: String, onClick: () -> Unit) {
    Box(
        Modifier.heightIn(min = 44.dp).background(Tokens.Card, RoundedCornerShape(12.dp))
            .border(1.dp, Tokens.Line, RoundedCornerShape(12.dp))
            .clickable(role = Role.Button, onClick = onClick).padding(horizontal = 12.dp),
        contentAlignment = Alignment.Center,
    ) { Text(text, fontSize = 14.sp, fontWeight = FontWeight.Medium, color = Tokens.Text) }
}

/** "‹ Oct", the month in the middle, "Dec ›". The right button is missing on the current month, like on the website. */
@Composable
fun MonthNav(title: String, prev: String, next: String?, onPrev: () -> Unit, onNext: () -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.weight(1f), contentAlignment = Alignment.CenterStart) { PillLink("‹ " + Format.monthLabel(prev, true), onPrev) }
        Text(title, fontSize = 20.sp, fontWeight = FontWeight.SemiBold, color = Tokens.Text, textAlign = TextAlign.Center, modifier = Modifier.padding(horizontal = 8.dp))
        Box(Modifier.weight(1f), contentAlignment = Alignment.CenterEnd) {
            if (next != null) PillLink(Format.monthLabel(next, true) + " ›", onNext)
        }
    }
}

@Composable
fun ScreenTitle(text: String) {
    Text(text, fontSize = 22.sp, fontWeight = FontWeight.SemiBold, color = Tokens.Text, modifier = Modifier.padding(vertical = 8.dp))
}

@Composable
fun SectionTitle(text: String, modifier: Modifier = Modifier) {
    Text(text, fontSize = 18.sp, fontWeight = FontWeight.SemiBold, color = Tokens.Text, modifier = modifier)
}

@Composable
fun Kpi(label: String, value: String, note: String, valueColor: Color, modifier: Modifier = Modifier, noteColor: Color = Tokens.Muted, compact: Boolean = false) {
    Panel(modifier, padding = 14) {
        Column {
            Text(label, fontSize = 12.sp, fontWeight = FontWeight.Medium, color = Tokens.Muted, letterSpacing = 0.4.sp)
            Text(value, fontSize = 20.sp, fontWeight = FontWeight.Bold, color = valueColor)
            if (note.isNotEmpty() || !compact) Text(note, fontSize = 12.sp, color = noteColor)
        }
    }
}

// ---- entries --------------------------------------------------------------------------------------

/**
 * One entry as a list row: avatar letter, payee, date and category, badges, amount. A pending entry also gets
 * Confirm and Edit. [showDate] is false under a day header that already names the day.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun EntryRow(
    e: Entry,
    today: String,
    showDate: Boolean,
    onOpen: () -> Unit,
    onConfirm: () -> Unit,
) {
    Column(Modifier.fillMaxWidth().padding(vertical = 10.dp)) {
        Row(Modifier.fillMaxWidth().clickable(onClick = onOpen), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Box(Modifier.size(40.dp).background(Tokens.Soft, RoundedCornerShape(12.dp)), contentAlignment = Alignment.Center) {
                Text(Format.initial(e.counterparty), color = Tokens.Muted, fontWeight = FontWeight.SemiBold)
            }
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text(
                    e.counterparty ?: "(no payee)", fontWeight = if (e.counterparty == null) FontWeight.Medium else FontWeight.SemiBold,
                    color = if (e.counterparty == null) Tokens.Muted else Tokens.Text,
                )
                val line = listOfNotNull(
                    if (showDate) Format.shortDay(e.occurredOn, today) else null,
                    e.category?.let { Format.capFirst(it) },
                ).joinToString(" · ")
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    if (line.isNotEmpty()) Text(line, fontSize = 14.sp, color = Tokens.Muted)
                    if (e.categorySuggested) Badge("Suggested", Tokens.AccentSoft, Tokens.Accent)
                    if (e.pending) Badge("Needs review", Tokens.WarnSoft, Tokens.Warn)
                    if (e.offset) Badge("Offset", Tokens.AccentSoft, Tokens.Accent)
                    e.source?.let { Badge(it, Tokens.AccentSoft, Tokens.Accent) }
                }
                if (!e.note.isNullOrBlank()) Text(e.note, fontSize = 14.sp, color = Tokens.Muted)
            }
            Text(
                Format.signed(e.direction, e.amountMinor), fontWeight = FontWeight.SemiBold,
                color = if (e.income) Tokens.In else Tokens.Out,
            )
        }
        if (e.pending) {
            Row(Modifier.fillMaxWidth().padding(start = 52.dp, top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                AppButton("Confirm", onConfirm, Modifier.weight(1f), small = true)
                AppButton("Edit", onOpen, Modifier.weight(1f), kind = Kind.Outline, small = true)
            }
        }
    }
}

@Composable
fun Divider1() {
    Box(Modifier.fillMaxWidth().height(1.dp).background(Tokens.Line))
}

// ---- charts ---------------------------------------------------------------------------------------

fun parseColor(hex: String): Color = try {
    Color(android.graphics.Color.parseColor(hex))
} catch (e: IllegalArgumentException) {
    Tokens.Muted
}

/** The category donut with the total in the middle. Every slice is also named in the legend next to it. */
@Composable
fun Donut(groups: List<CategoryGroup>, centre: String, modifier: Modifier = Modifier) {
    Box(modifier.size(160.dp), contentAlignment = Alignment.Center) {
        Canvas(Modifier.size(160.dp)) {
            val stroke = size.minDimension * 0.26f
            val arcSize = Size(size.minDimension - stroke, size.minDimension - stroke)
            val topLeft = Offset(stroke / 2, stroke / 2)
            val sum = groups.sumOf { it.total }.toFloat()
            if (sum <= 0f) {
                drawArc(Tokens.Line, 0f, 360f, false, topLeft, arcSize, style = Stroke(stroke))
            } else {
                var start = -90f
                groups.forEach { g ->
                    val sweep = g.total / sum * 360f
                    drawArc(parseColor(g.color), start, sweep, false, topLeft, arcSize, style = Stroke(stroke, cap = StrokeCap.Butt))
                    start += sweep
                }
            }
        }
        Text(centre, fontWeight = FontWeight.Bold, fontSize = 14.sp, color = Tokens.Text, textAlign = TextAlign.Center)
    }
}

/** A drop-down of [options] (value to label). Shows [text] as the chosen one. */
@Composable
fun <T> SelectField(label: String, text: String, options: List<Pair<T, String>>, modifier: Modifier = Modifier, onSelect: (T) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box(modifier) {
        OutlinedTextField(
            value = text, onValueChange = {}, readOnly = true, label = { Text(label) }, singleLine = true,
            shape = RoundedCornerShape(12.dp), modifier = Modifier.fillMaxWidth(),
            trailingIcon = { Icon24(Ic.Next, Tokens.Muted, 16.dp, Modifier.padding(end = 4.dp)) },
        )
        Box(Modifier.matchParentSize().clickable { open = true })
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            options.forEach { (value, name) -> DropdownMenuItem(text = { Text(name) }, onClick = { open = false; onSelect(value) }) }
        }
    }
}
