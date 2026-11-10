package app.expense.notifier.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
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
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.expense.notifier.api.Breakdown
import app.expense.notifier.api.MonthTotal
import app.expense.notifier.api.stats

/** Totals for a month, 3 months or 12 months: category donuts, top payees and the last 12 months. */
@Composable
fun StatsScreen(vm: AppViewModel) {
    var month by rememberSaveable { mutableStateOf<String?>(null) }
    var span by rememberSaveable { mutableIntStateOf(1) }
    val loader = rememberLoader(vm, month to span) { stats(month, span) }

    Column(
        Modifier.fillMaxSize().statusBarsPadding().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        LoadView(loader) { s ->
            MonthNav(
                if (s.span == 1) Format.monthLabel(s.month) else Format.monthLabel(s.rangeStart) + " to " + Format.monthLabel(s.month),
                s.prevMonth, s.nextMonth, { month = s.prevMonth }, { s.nextMonth?.let { month = it } },
            )
            Text("Amounts in THB. Only confirmed entries are counted.", fontSize = 12.sp, color = Tokens.Muted)
            Segmented(listOf(1 to "Month", 3 to "3 months", 12 to "12 months"), span) { span = it }
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                Kpi("Income", Format.minor(s.income), "", Tokens.In, Modifier.weight(1f), compact = true)
                Kpi("Expense", Format.minor(s.expense), "", Tokens.Out, Modifier.weight(1f), compact = true)
            }
            Kpi("Net", Format.minor(s.net), if (s.income > 0) "${s.net * 100 / s.income}% of income kept" else "No income yet", Tokens.Text)

            BreakdownPanel("Expenses by category", s.expenseBreakdown)
            BreakdownPanel("Income by category", s.incomeBreakdown)

            Panel {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    SectionTitle("Top payees")
                    if (s.payees.isEmpty()) Text("No expenses with a payee in this period.", color = Tokens.Muted)
                    s.payees.forEachIndexed { i, p ->
                        if (i > 0) Divider1()
                        Row(Modifier.fillMaxWidth().padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Text(p.name, Modifier.weight(1f), color = Tokens.Text)
                            Text("${p.count}×", Modifier.width(40.dp), fontSize = 14.sp, color = Tokens.Muted, textAlign = androidx.compose.ui.text.style.TextAlign.End)
                            Text(Format.minor(p.total), fontWeight = FontWeight.SemiBold, color = Tokens.Text)
                        }
                    }
                }
            }

            Panel {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    SectionTitle("Last 12 months")
                    Row(horizontalArrangement = Arrangement.spacedBy(14.dp), verticalAlignment = Alignment.CenterVertically) {
                        Legend(Tokens.In, "Income")
                        Legend(Tokens.Out, "Expense")
                    }
                    YearBars(s.months)
                }
            }
        }
    }
}

@Composable
private fun Legend(color: androidx.compose.ui.graphics.Color, text: String) {
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        Box(Modifier.size(12.dp).background(color, RoundedCornerShape(3.dp)))
        Text(text, fontSize = 14.sp, color = Tokens.Muted)
    }
}

@Composable
private fun BreakdownPanel(title: String, data: Breakdown) {
    Panel {
        Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
            SectionTitle(title)
            if (data.groups.isEmpty()) {
                Text("Nothing here for this period.", color = Tokens.Muted)
            } else {
                Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) { Donut(data.groups, Format.minor(data.total)) }
                data.groups.forEachIndexed { i, g ->
                    if (i > 0) Divider1()
                    Column(Modifier.padding(vertical = 2.dp)) {
                        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Box(Modifier.size(12.dp).background(parseColor(g.color), RoundedCornerShape(3.dp)))
                            Text(Format.capFirst(g.name), Modifier.weight(1f), color = Tokens.Text)
                            Text(String.format(java.util.Locale.US, "%.1f%%", g.pct), Modifier.width(56.dp), fontSize = 14.sp, color = Tokens.Muted, textAlign = androidx.compose.ui.text.style.TextAlign.End)
                            Text(Format.minor(g.total), Modifier.width(96.dp), fontWeight = FontWeight.SemiBold, color = Tokens.Text, textAlign = androidx.compose.ui.text.style.TextAlign.End)
                        }
                        g.children.forEach { c ->
                            Row(Modifier.fillMaxWidth().padding(start = 20.dp, top = 2.dp), horizontalArrangement = Arrangement.SpaceBetween) {
                                Text(Format.capFirst(c.name), fontSize = 14.sp, color = Tokens.Muted)
                                Text(Format.minor(c.total), fontSize = 14.sp, color = Tokens.Muted)
                            }
                        }
                    }
                }
            }
        }
    }
}

/** Income and expense bars per month. Months before the first activity are left out; later empty months stay, so gaps show. */
@Composable
private fun YearBars(months: List<MonthTotal>) {
    val start = months.indexOfFirst { it.income > 0 || it.expense > 0 }
    if (start < 0) {
        Text("No entries in the last 12 months.", color = Tokens.Muted)
        return
    }
    val shown = months.drop(start)
    val peak = months.maxOf { maxOf(it.income, it.expense) }.coerceAtLeast(1L)
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        shown.forEach { m ->
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(Format.monthLabel(m.month), Modifier.width(76.dp), fontSize = 14.sp, color = Tokens.Muted)
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                    BarLine(m.income, peak, Tokens.In)
                    BarLine(m.expense, peak, Tokens.Out)
                }
            }
        }
    }
}

@Composable
private fun BarLine(value: Long, peak: Long, color: androidx.compose.ui.graphics.Color) {
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Box(Modifier.weight((value.toFloat() / peak).coerceIn(0.01f, 1f) * 0.6f).height(12.dp).background(color, RoundedCornerShape(3.dp)))
        Text(Format.minor(value), fontSize = 12.sp, fontWeight = FontWeight.SemiBold, color = Tokens.Text, maxLines = 1)
        Box(Modifier.weight((1f - (value.toFloat() / peak).coerceIn(0.01f, 1f) * 0.6f).coerceAtLeast(0.01f)))
    }
}
