package app.expense.notifier.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.expense.notifier.api.ApiException
import app.expense.notifier.api.DayDetail
import app.expense.notifier.api.Entry
import app.expense.notifier.api.confirm
import app.expense.notifier.api.day
import kotlinx.coroutines.launch

/** A day's entries, opened by a second tap on that day's tile in the widget. */
@Composable
fun DayEntriesScreen(vm: AppViewModel, date: String, onOpenEntry: (String) -> Unit, onBack: () -> Unit) {
    val loader = rememberLoader(vm, date) { day(date) }
    DayPage(vm, date, onOpenEntry, onBack, loader) { detail, rows ->
        Panel {
            Column {
                if (detail.entries.isEmpty()) Text("No entries on this day.", color = Tokens.Muted)
                detail.entries.forEachIndexed { i, e ->
                    if (i > 0) Divider1()
                    rows(e)
                }
            }
        }
    }
}

/** A day's spending by category in detail, opened by a tap on the widget's bar; a category opens its entries. */
@Composable
fun DayCategoriesScreen(vm: AppViewModel, date: String, onOpenEntry: (String) -> Unit, onBack: () -> Unit) {
    val loader = rememberLoader(vm, date) { day(date) }
    var open by remember(date) { mutableStateOf<String?>(null) }
    DayPage(vm, date, onOpenEntry, onBack, loader) { detail, rows ->
        Panel {
            Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                if (detail.parts.isEmpty()) {
                    Text("Nothing spent on this day.", color = Tokens.Muted)
                    return@Column
                }
                // The same bar as the widget, wider and taller.
                Row(Modifier.fillMaxWidth().height(18.dp).clip(RoundedCornerShape(9.dp)), horizontalArrangement = Arrangement.spacedBy(2.dp)) {
                    detail.parts.forEach { p -> Box(Modifier.weight(p.total.toFloat()).fillMaxHeight().background(parseColor(p.color))) }
                }
                detail.parts.forEach { p ->
                    val pct = (p.total * 100.0 / detail.total).let { if (it < 1) "<1" else Math.round(it).toString() }
                    Column {
                        Row(
                            Modifier.fillMaxWidth().heightIn(min = 48.dp).clickable { open = if (open == p.name) null else p.name },
                            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp),
                        ) {
                            ColorDot(p.color, 12.dp)
                            Column(Modifier.weight(1f)) {
                                Text(Format.capFirst(p.name), fontWeight = FontWeight.SemiBold, color = Tokens.Text)
                                Text("$pct% · ${p.count} ${if (p.count == 1) "entry" else "entries"}", fontSize = 13.sp, color = Tokens.Muted)
                            }
                            Text(Format.minor(p.total), fontWeight = FontWeight.SemiBold, color = Tokens.Text)
                            Icon24(Ic.Next, Tokens.Muted, 16.dp, Modifier.rotate(if (open == p.name) -90f else 90f))
                        }
                        if (open == p.name) {
                            Column(Modifier.padding(start = 8.dp)) {
                                inCategory(detail, p.name).forEachIndexed { i, e ->
                                    if (i > 0) Divider1()
                                    rows(e)
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

/** The entries counted in [name] on that day: same rules as the totals (expenses, not rejected, not excluded). */
private fun inCategory(detail: DayDetail, name: String): List<Entry> = detail.entries.filter { e ->
    !e.income && e.uncounted == null && !e.offset && e.expected == null &&
        (e.category ?: "No category").equals(name, ignoreCase = true)
}

/** Header, the day's total and the given body; [body] gets a row builder that opens or confirms an entry. */
@Composable
private fun DayPage(
    vm: AppViewModel,
    date: String,
    onOpenEntry: (String) -> Unit,
    onBack: () -> Unit,
    loader: Loader<DayDetail>,
    body: @Composable (DayDetail, @Composable (Entry) -> Unit) -> Unit,
) {
    val scope = rememberCoroutineScope()
    var problem by remember { mutableStateOf<String?>(null) }
    val today = remember { Format.today() }
    Column(Modifier.fillMaxSize().statusBarsPadding().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        ScreenHeader(Format.longDate(date), onBack)
        problem?.let { ErrorBox(it) }
        LoadView(loader) { detail ->
            Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Text("Spent " + Format.minor(detail.total), fontSize = 22.sp, fontWeight = FontWeight.Bold, color = Tokens.Text)
                body(detail) { e ->
                    EntryRow(
                        e, today, showDate = false, onOpen = { onOpenEntry(e.id) },
                        onConfirm = {
                            scope.launch {
                                problem = null
                                try {
                                    vm.call { confirm(e.id) }
                                    vm.changed()
                                } catch (x: ApiException) {
                                    problem = x.message
                                }
                            }
                        },
                    )
                }
            }
        }
    }
}
