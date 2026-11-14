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
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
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
import androidx.compose.runtime.currentCompositeKeyHash
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.rotate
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
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewmodel.compose.viewModel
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
    // The last value of every loader lives in a ViewModel of the screen's back-stack entry. When the screen comes back
    // (for example after Edit) it starts with that data instead of a spinner, so the page is as tall as before and the
    // saved scroll position is kept instead of being clamped to the top.
    val cache = viewModel<LoaderCache>()
    val cacheKey = key to currentCompositeKeyHash
    val loader = remember(key) {
        Loader<T>().also { l ->
            @Suppress("UNCHECKED_CAST")
            (cache.last[cacheKey] as T?)?.let { l.state = Load.Ready(it) }
        }
    }
    val version = vm.dataVersion
    LaunchedEffect(key, version, loader.tick) {
        if (loader.state !is Load.Ready) loader.state = Load.Loading
        loader.state = try {
            Load.Ready(vm.call(block)).also { cache.last[cacheKey] = it.value }
        } catch (e: ApiException) {
            Load.Failed(e.message.orEmpty())
        }
    }
    return loader
}

/** Last loaded value of each loader of one screen (see [rememberLoader]). */
class LoaderCache : ViewModel() {
    val last = HashMap<Any?, Any?>()
}

/** A spinner that only appears if loading takes longer than 400 ms; a quicker load would flash a dot for one frame. */
@Composable
fun DelayedSpinner() {
    var show by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) {
        kotlinx.coroutines.delay(400)
        show = true
    }
    Box(Modifier.fillMaxWidth().padding(48.dp), contentAlignment = Alignment.Center) { if (show) CircularProgressIndicator() }
}

/** Shows a spinner, an error with Try again, or [content] with the loaded value. */
@Composable
fun <T> LoadView(loader: Loader<T>, content: @Composable (T) -> Unit) {
    when (val s = loader.state) {
        Load.Loading -> DelayedSpinner()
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

enum class Kind { Primary, Outline, Ghost, Danger, DangerOutline }

@Composable
fun AppButton(text: String, onClick: () -> Unit, modifier: Modifier = Modifier, kind: Kind = Kind.Primary, enabled: Boolean = true, small: Boolean = false) {
    val min = if (small) 40.dp else 48.dp
    val shape = RoundedCornerShape(if (small) 10.dp else 12.dp)
    val padding = if (small) PaddingValues(horizontal = 12.dp) else ButtonDefaults.ContentPadding
    val mod = modifier.heightIn(min = min)
    when (kind) {
        Kind.Primary -> Button(
            onClick, mod, enabled, shape = shape, contentPadding = padding,
            colors = ButtonDefaults.buttonColors(disabledContainerColor = Color(0xFFCBD5E1), disabledContentColor = Tokens.Muted),
        ) { Text(text, fontWeight = FontWeight.Medium) }
        Kind.Outline -> OutlinedButton(onClick, mod, enabled, shape = shape, contentPadding = padding, border = BorderStroke(1.dp, Tokens.Accent)) {
            Text(text, color = Tokens.Accent, fontWeight = FontWeight.Medium)
        }
        Kind.Ghost -> TextButton(onClick, mod, enabled, shape = shape, contentPadding = padding) { Text(text, color = Tokens.Muted, fontWeight = FontWeight.Medium) }
        Kind.DangerOutline -> OutlinedButton(onClick, mod, enabled, shape = shape, contentPadding = padding, border = BorderStroke(1.dp, Tokens.Out)) {
            Text(text, color = Tokens.Out, fontWeight = FontWeight.Medium)
        }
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

/** A caption above a field, so every form labels its fields the same way (a floating label only moves once the field is filled). */
@Composable
fun Labeled(label: String, modifier: Modifier = Modifier, content: @Composable () -> Unit) {
    Column(modifier, verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(label, fontSize = 14.sp, fontWeight = FontWeight.Medium, color = Tokens.Text)
        content()
    }
}

/** True when the account tracks expenses only: screens leave out income, net, the income chip and the type switch. */
val LocalExpenseOnly = androidx.compose.runtime.compositionLocalOf { false }

/** Which bank account the money left ("From CU") or entered ("To CU"), when a bank source said so. */
@Composable
fun AccountText(e: Entry) {
    e.account?.let { Text((if (e.income) "To " else "From ") + it, fontSize = 14.sp, color = Tokens.Muted) }
}

/** The signed amount, red for an expense and green for income. */
@Composable
fun Amount(e: Entry) {
    Text(Format.signed(e.direction, e.amountMinor), fontWeight = FontWeight.SemiBold, color = if (e.income) Tokens.In else Tokens.Out)
}

/**
 * The time line of a row with, at its right end under the amount, how the entry was paid: Card payment in blue, Cash in
 * green, Transfer in purple. On the same line as the time, so the label adds no empty band under the payee.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun MetaWithPayment(e: Entry, meta: @Composable () -> Unit) {
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
        FlowRow(Modifier.weight(1f), horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) { meta() }
        // A payee-less card payment is already named "Card payment": the same words again as a label say nothing new.
        Format.paymentLabel(e.payment, e.cardCheck)?.takeUnless { e.counterparty == null && it == "Card payment" }?.let { label ->
            val color = when (label) {
                "Cash" -> Tokens.In
                "Transfer" -> Color(0xFF7C3AED)
                else -> Tokens.Accent
            }
            Text(
                label, Modifier.border(1.dp, color, RoundedCornerShape(8.dp)).padding(horizontal = 8.dp, vertical = 2.dp),
                fontSize = 12.sp, fontWeight = FontWeight.Medium, color = color,
            )
        }
    }
}

/** The note without the "Card payment" label (the label under the amount says it); a ride shows its type, then the route. */
@Composable
fun EntryNote(note: String?) {
    val text = Format.noteWithoutCardLabel(note) ?: return
    val ride = Format.ride(text)
    if (ride == null) {
        Text(text, fontSize = 14.sp, color = Tokens.Muted)
        return
    }
    val (type, from, to) = ride
    Text(type, fontSize = 14.sp, color = Tokens.Muted)
    Text(
        androidx.compose.ui.text.buildAnnotatedString {
            val bold = androidx.compose.ui.text.SpanStyle(fontWeight = FontWeight.Bold, color = Tokens.Text)
            pushStyle(bold); append(from); pop()
            append(" to ")
            pushStyle(bold); append(to); pop()
        },
        fontSize = 14.sp, color = Tokens.Muted,
    )
}

/** A row of equal choices in one grey track; the chosen one is lifted. Used for Expense/Income and for the Stats period. */
@Composable
fun <T> Segmented(options: List<Pair<T, String>>, selected: T, modifier: Modifier = Modifier, colorOf: (T) -> Color = { Tokens.Accent }, onSelect: (T) -> Unit) {
    Row(modifier.fillMaxWidth().background(Tokens.Soft, RoundedCornerShape(12.dp)).padding(3.dp), horizontalArrangement = Arrangement.spacedBy(2.dp)) {
        options.forEach { (value, label) ->
            val on = value == selected
            Box(
                Modifier.weight(1f).heightIn(min = 44.dp).background(if (on) Tokens.Card else Tokens.Soft, RoundedCornerShape(10.dp))
                    .clickable(role = Role.RadioButton) { onSelect(value) },
                contentAlignment = Alignment.Center,
            ) { Text(label, fontWeight = FontWeight.Medium, color = if (on) colorOf(value) else Tokens.Muted) }
        }
    }
}

/** A long explanation folded to two lines; tapping opens it. Keeps pages from starting with a wall of grey text. */
@Composable
fun HelpText(text: String, modifier: Modifier = Modifier) {
    var open by remember { mutableStateOf(false) }
    Column(modifier.fillMaxWidth().clickable { open = !open }) {
        Text(text, fontSize = 14.sp, color = Tokens.Muted, maxLines = if (open) Int.MAX_VALUE else 2, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis)
        Text(if (open) "Show less" else "Show more", fontSize = 14.sp, fontWeight = FontWeight.Medium, color = Tokens.Accent, modifier = Modifier.heightIn(min = 32.dp).padding(top = 6.dp))
    }
}

/** Says once that every amount is in baht (the lists show bare numbers). */
@Composable
fun CurrencyNote(text: String = "Amounts in THB") {
    Text(text, fontSize = 12.sp, color = Tokens.Muted)
}

/** Asks before something that touches many entries at once. */
@Composable
fun ConfirmAllDialog(count: Int, onYes: () -> Unit, onNo: () -> Unit, skipped: Int = 0) {
    AlertDialog(
        onDismissRequest = onNo,
        title = { Text("Confirm $count ${if (count == 1) "entry" else "entries"}?") },
        text = {
            Text(
                "They will count in your totals. You can still edit or delete them later." +
                    if (skipped > 0) " $skipped that look like duplicates stay in Review." else "",
            )
        },
        confirmButton = { Button(onClick = onYes) { Text("Confirm all") } },
        dismissButton = { TextButton(onClick = onNo) { Text("Cancel") } },
    )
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
            Text(label.uppercase(), fontSize = 12.sp, fontWeight = FontWeight.Medium, color = Tokens.Muted, letterSpacing = 0.4.sp)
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
                // The amount sits beside the payee, so the date and badges below get the full width and stay on one line.
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(
                        Format.payeeName(e.counterparty, e.cardCheck, e.payment), Modifier.weight(1f),
                        fontWeight = if (e.counterparty == null) FontWeight.Medium else FontWeight.SemiBold,
                        color = if (e.counterparty == null) Tokens.Muted else Tokens.Text,
                    )
                    Amount(e)
                }
                MetaWithPayment(e) {
                    Format.dayAndTime(e.occurredOn, today, e.time, showDate).takeIf { it.isNotEmpty() }?.let { Text(it, fontSize = 14.sp, color = Tokens.Muted) }
                    e.category?.let {
                        Row(horizontalArrangement = Arrangement.spacedBy(5.dp), verticalAlignment = Alignment.CenterVertically) {
                            ColorDot(e.categoryColor, 10.dp)
                            Text(Format.capFirst(it), fontSize = 14.sp, color = Tokens.Muted)
                        }
                    }
                    AccountText(e)
                    if (e.categorySuggested) Badge("Suggested", Tokens.AccentSoft, Tokens.Accent)
                    if (e.pending) Badge("Needs review", Tokens.WarnSoft, Tokens.Warn)
                    when (e.expected) {
                        "due" -> Badge("Waiting for the charge", Tokens.Soft, Tokens.Muted)
                        "late" -> Badge("Not charged yet", Tokens.WarnSoft, Tokens.Warn)
                    }
                    if (e.uncounted != null) Badge(e.uncounted, Tokens.AccentSoft, Tokens.Accent)
                    else if (e.offset) Badge("Offset", Tokens.AccentSoft, Tokens.Accent)
                    e.countsIn?.let { Badge("Counts in " + Format.monthLabel(it), Tokens.AccentSoft, Tokens.Accent) }
                    // Waiting for the bank's mail: until then the app cannot tell a transfer from a card payment.
                    e.cardWaitUntil?.let { Badge("Card or transfer? Decided " + (Format.sourceTime(it) ?: it), Tokens.Soft, Tokens.Muted) }
                }
                EntryNote(e.note)
            }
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
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            Text("Total", fontSize = 11.sp, color = Tokens.Muted)
            Text(centre, fontWeight = FontWeight.Bold, fontSize = 14.sp, color = Tokens.Text, textAlign = TextAlign.Center)
        }
    }
}

/** Like [SelectField] but the choices open in a dialog with a search box: for long lists such as the apps on the phone. */
@Composable
fun <T> SearchableSelect(label: String, text: String, options: List<Pair<T, String>>, modifier: Modifier = Modifier, onSelect: (T) -> Unit) {
    var open by remember { mutableStateOf(false) }
    var query by remember { mutableStateOf("") }
    Labeled(label, modifier) {
        Box {
            OutlinedTextField(
                value = text, onValueChange = {}, readOnly = true, singleLine = true,
                shape = RoundedCornerShape(12.dp), modifier = Modifier.fillMaxWidth(),
                trailingIcon = { Icon24(Ic.Next, Tokens.Muted, 16.dp, Modifier.padding(end = 4.dp).rotate(90f)) },
            )
            Box(Modifier.matchParentSize().clickable { query = ""; open = true })
        }
    }
    if (open) {
        AlertDialog(
            onDismissRequest = { open = false },
            title = { Text(label) },
            text = {
                Column {
                    OutlinedTextField(
                        value = query, onValueChange = { query = it }, singleLine = true, placeholder = { Text("Search") },
                        shape = RoundedCornerShape(12.dp), modifier = Modifier.fillMaxWidth(),
                    )
                    androidx.compose.foundation.lazy.LazyColumn(Modifier.heightIn(max = 360.dp).padding(top = 8.dp)) {
                        items(options.filter { it.second.contains(query.trim(), ignoreCase = true) }) { (value, name) ->
                            Text(name, Modifier.fillMaxWidth().clickable { open = false; onSelect(value) }.padding(vertical = 12.dp), color = Tokens.Text)
                        }
                    }
                }
            },
            confirmButton = {},
            dismissButton = { TextButton(onClick = { open = false }) { Text("Cancel") } },
        )
    }
}

/** The small round colour of a category (grey when it has none). */
@Composable
fun ColorDot(color: String?, size: androidx.compose.ui.unit.Dp = 12.dp) {
    Box(Modifier.size(size).background(color?.let(::parseColor) ?: Tokens.Muted, CircleShape))
}

/** A drop-down of [options] (value to label). Shows [text] as the chosen one. */
@Composable
fun <T> SelectField(label: String, text: String, options: List<Pair<T, String>>, modifier: Modifier = Modifier, onSelect: (T) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Labeled(label, modifier) {
        Box {
            OutlinedTextField(
                value = text, onValueChange = {}, readOnly = true, singleLine = true,
                shape = RoundedCornerShape(12.dp), modifier = Modifier.fillMaxWidth(),
                trailingIcon = { Icon24(Ic.Next, Tokens.Muted, 16.dp, Modifier.padding(end = 4.dp).rotate(90f)) },
            )
            Box(Modifier.matchParentSize().clickable { open = true })
            DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
                options.forEach { (value, name) -> DropdownMenuItem(text = { Text(name) }, onClick = { open = false; onSelect(value) }) }
            }
        }
    }
}
