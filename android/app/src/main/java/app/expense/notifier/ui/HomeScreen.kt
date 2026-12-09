package app.expense.notifier.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.expense.notifier.Setup
import app.expense.notifier.api.ApiException
import app.expense.notifier.api.Home
import app.expense.notifier.api.confirm
import app.expense.notifier.api.home
import kotlinx.coroutines.launch

@Composable
fun HomeScreen(vm: AppViewModel, onOpenEntry: (String) -> Unit, onViewAll: (String) -> Unit) {
    var month by rememberSaveable { mutableStateOf<String?>(null) }
    val loader = rememberLoader(vm, month) { home(month) }
    val scope = rememberCoroutineScope()
    var problem by remember { mutableStateOf<String?>(null) }
    val needs by Setup.open.collectAsState()
    val context = LocalContext.current

    fun run(block: suspend () -> Unit) = scope.launch {
        problem = null
        try {
            block()
            vm.changed()
        } catch (e: ApiException) {
            problem = e.message
        }
    }

    Column(
        Modifier.fillMaxSize().statusBarsPadding().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        problem?.let { ErrorBox(it) }
        // What the app needs from the owner (access, battery, update): shown here instead of phone notifications.
        needs.forEach { need ->
            Surface(
                modifier = Modifier.fillMaxWidth().clickable {
                    try { context.startActivity(Setup.intent(context, need)) } catch (e: android.content.ActivityNotFoundException) { problem = "This phone has no page for that setting." }
                },
                shape = RoundedCornerShape(12.dp), color = Tokens.WarnSoft,
            ) {
                Column(Modifier.padding(horizontal = 16.dp, vertical = 12.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    Text(need.title, color = Tokens.Warn, fontWeight = FontWeight.SemiBold)
                    Text(need.text, color = Tokens.Warn, fontSize = 14.sp)
                }
            }
        }
        LoadView(loader) { h ->
            HomeBody(
                h,
                onMonth = { month = it },
                onOpenEntry = onOpenEntry,
                onViewAll = { onViewAll(h.month) },
                onConfirm = { id -> run { vm.call { confirm(id) } } },
            )
        }
        Spacer(Modifier.height(8.dp))
    }
}

@Composable
private fun HomeBody(
    h: Home,
    onMonth: (String) -> Unit,
    onOpenEntry: (String) -> Unit,
    onViewAll: () -> Unit,
    onConfirm: (String) -> Unit,
) {
    val today = remember { Format.today() }
    MonthNav(Format.monthLabel(h.month), h.prevMonth, h.nextMonth, { onMonth(h.prevMonth) }, { h.nextMonth?.let(onMonth) })
    CurrencyNote()

    h.mailProblems.takeIf { it.isNotEmpty() }?.let { ErrorBox("Mail sync problem\n" + it.joinToString("\n")) }
    h.readerProblem?.let { ErrorBox("Slips and receipt mails are not being read\n" + it) }

    val only = LocalExpenseOnly.current
    Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        if (!only) Kpi("INCOME", Format.minor(h.income), "${h.incomeCount} ${if (h.incomeCount == 1) "entry" else "entries"}", Tokens.In, Modifier.weight(1f))
        val change = h.expenseChange
        Kpi(
            "EXPENSE", Format.minor(h.expense),
            if (change == null) "No earlier month" else String.format(java.util.Locale.US, "%+.1f%% vs last month", change),
            Tokens.Out, Modifier.weight(1f),
            noteColor = if (change == null) Tokens.Muted else if (change > 0) Tokens.Out else Tokens.In,
        )
        if (only) Kpi("SPENT TODAY", Format.minor(h.spentToday), "${h.spentTodayCount} confirmed", Tokens.Text, Modifier.weight(1f))
    }
    if (!only) Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        Kpi("NET", Format.minor(h.net), h.kept?.let { "$it% of income kept" } ?: "No income yet", Tokens.Text, Modifier.weight(1f))
        Kpi("SPENT TODAY", Format.minor(h.spentToday), "${h.spentTodayCount} confirmed", Tokens.Text, Modifier.weight(1f))
    }

    Panel {
        Column {
            Row(verticalAlignment = Alignment.CenterVertically) {
                SectionTitle("Recent", Modifier.weight(1f))
                TextButton(onClick = onViewAll, modifier = Modifier.height(44.dp)) { Text("View all", fontWeight = FontWeight.SemiBold) }
            }
            if (h.recent.isEmpty()) {
                Text("No entries this month.", color = Tokens.Muted, modifier = Modifier.padding(vertical = 8.dp))
            }
            h.recent.forEachIndexed { i, e ->
                if (i > 0) Divider1()
                EntryRow(e, today, showDate = true, onOpen = { onOpenEntry(e.id) }, onConfirm = { onConfirm(e.id) })
            }
        }
    }

    Panel {
        Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
            SectionTitle("Spending by category")
            if (h.breakdown.groups.isEmpty()) {
                Text("No confirmed expenses yet.", color = Tokens.Muted)
            } else {
                Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) { Donut(h.breakdown.groups, Format.minor(h.breakdown.total)) }
                h.breakdown.groups.forEachIndexed { i, g ->
                    if (i > 0) Divider1()
                    Row(Modifier.fillMaxWidth().padding(vertical = 2.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Box(Modifier.size(12.dp).background(parseColor(g.color), RoundedCornerShape(3.dp)))
                        Text(Format.capFirst(g.name), Modifier.weight(1f), color = Tokens.Text)
                        Text(String.format(java.util.Locale.US, "%.1f%%", g.pct), Modifier.width(56.dp), fontSize = 14.sp, color = Tokens.Muted, textAlign = TextAlign.End)
                        Text(Format.minor(g.total), Modifier.width(96.dp), fontWeight = FontWeight.SemiBold, color = Tokens.Text, textAlign = TextAlign.End)
                    }
                }
            }
        }
    }

    Panel {
        Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
            SectionTitle("Expense, last 6 months")
            MonthBars(h.months.map { it.month to it.expense })
        }
    }
}

/** Month columns with the amount above and the month number below; empty months keep a faint stub. */
@Composable
fun MonthBars(values: List<Pair<String, Long>>) {
    val peak = (values.maxOfOrNull { it.second } ?: 0L).coerceAtLeast(1L)
    Row(Modifier.fillMaxWidth().height(190.dp), horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.Bottom) {
        values.forEachIndexed { i, (month, amount) ->
            val last = i == values.lastIndex
            Column(Modifier.weight(1f), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Bottom) {
                Text(
                    if (amount > 0) Format.minor(amount) else "–", fontSize = 10.sp, color = Tokens.Muted,
                    textAlign = TextAlign.Center, maxLines = 1,
                )
                Spacer(Modifier.height(4.dp))
                val bar = (amount * 110 / peak).toInt().coerceAtLeast(4)
                Box(
                    Modifier.fillMaxWidth().height(bar.dp).background(
                        if (amount == 0L) Tokens.Line else if (last) Tokens.Accent else Color(0xFF8FAAF0), RoundedCornerShape(topStart = 6.dp, topEnd = 6.dp),
                    ),
                )
                Spacer(Modifier.height(6.dp))
                Text(Format.monthLabel(month, true), fontSize = 12.sp, color = Tokens.Muted)
            }
        }
    }
}
