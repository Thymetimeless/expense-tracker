package app.expense.notifier.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.expense.notifier.api.ApiException
import app.expense.notifier.api.EntriesFilter
import app.expense.notifier.api.confirm
import app.expense.notifier.api.entries
import kotlinx.coroutines.launch

/** All entries of one month: search, quick filters, more filters, totals, and the rows grouped by day. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun EntriesScreen(vm: AppViewModel, startMonth: String?, onOpenEntry: (String) -> Unit, onBack: () -> Unit) {
    var month by rememberSaveable { mutableStateOf(startMonth) }
    var q by rememberSaveable { mutableStateOf("") }
    var direction by rememberSaveable { mutableStateOf("") }
    var status by rememberSaveable { mutableStateOf("") }
    var category by rememberSaveable { mutableStateOf("") }
    var minAmount by rememberSaveable { mutableStateOf("") }
    var maxAmount by rememberSaveable { mutableStateOf("") }
    var more by rememberSaveable { mutableStateOf(false) }
    val filter = EntriesFilter(q.trim(), category, direction, status, minAmount.trim(), maxAmount.trim())
    val loader = rememberLoader(vm, month to filter) { entries(month, filter) }
    val scope = rememberCoroutineScope()
    var problem by remember { mutableStateOf<String?>(null) }
    var typed by rememberSaveable { mutableStateOf("") }
    var typedMin by rememberSaveable { mutableStateOf("") }
    var typedMax by rememberSaveable { mutableStateOf("") }

    Column(
        Modifier.fillMaxSize().statusBarsPadding().imePadding().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        ScreenHeader("Entries", onBack)
        problem?.let { ErrorBox(it) }

        (loader.state as? Load.Ready)?.value?.let { page ->
            MonthNav(Format.monthLabel(page.month), page.prevMonth, page.nextMonth, { month = page.prevMonth }, { page.nextMonth?.let { month = it } })
        }

        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            OutlinedTextField(
                value = typed, onValueChange = { typed = it }, singleLine = true, shape = RoundedCornerShape(12.dp),
                placeholder = { Text("Search payee, note or category") }, modifier = Modifier.weight(1f),
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                keyboardActions = KeyboardActions(onSearch = { q = typed }),
            )
            AppButton("Search", { q = typed }, kind = Kind.Outline)
        }

        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Chip("All", direction.isEmpty() && status.isEmpty()) { direction = ""; status = "" }
            Chip("Expense", direction == "expense") { direction = "expense"; status = "" }
            Chip("Income", direction == "income") { direction = "income"; status = "" }
            Chip("Needs review" + if (vm.pendingCount > 0) " (${vm.pendingCount})" else "", status == "pending_review") { status = "pending_review"; direction = "" }
        }

        Panel(padding = 0) {
            Column {
                Row(
                    Modifier.fillMaxWidth().heightIn(min = 48.dp).clickable { more = !more }.padding(horizontal = 14.dp),
                    verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween,
                ) {
                    Text("More filters" + if (category.isNotEmpty() || minAmount.isNotEmpty() || maxAmount.isNotEmpty()) " (on)" else "", fontWeight = FontWeight.SemiBold, color = Tokens.Text)
                    Text(if (more) "▴" else "▾", color = Tokens.Muted)
                }
                if (more) {
                    Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                        CategoryPicker(vm, null, category, "Category", allowAny = true) { category = it }
                        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                            OutlinedTextField(
                                value = typedMin, onValueChange = { typedMin = it }, label = { Text("Min amount") }, singleLine = true,
                                shape = RoundedCornerShape(12.dp), modifier = Modifier.weight(1f), keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                            )
                            OutlinedTextField(
                                value = typedMax, onValueChange = { typedMax = it }, label = { Text("Max amount") }, singleLine = true,
                                shape = RoundedCornerShape(12.dp), modifier = Modifier.weight(1f), keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                            )
                        }
                        (loader.state as? Load.Ready)?.value?.filterError?.let { ErrorBox(it) }
                        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                            AppButton("Apply", { minAmount = typedMin; maxAmount = typedMax }, Modifier.weight(1f))
                            AppButton("Clear", {
                                category = ""; minAmount = ""; maxAmount = ""; typedMin = ""; typedMax = ""; q = ""; typed = ""; direction = ""; status = ""
                            }, Modifier.weight(1f), kind = Kind.Outline)
                        }
                    }
                }
            }
        }

        LoadView(loader) { page ->
            val today = remember { Format.today() }
            Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    Kpi("Income", Format.minor(page.income), "", Tokens.In, Modifier.weight(1f), compact = true)
                    Kpi("Expense", Format.minor(page.expense), "", Tokens.Out, Modifier.weight(1f), compact = true)
                }
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    Kpi("Net", Format.minor(page.net), "", Tokens.Text, Modifier.weight(1f), compact = true)
                    Kpi("Entries", page.count.toString(), "", Tokens.Text, Modifier.weight(1f), compact = true)
                }
                if (page.days.isEmpty()) Text("No entries this month.", color = Tokens.Muted)
                page.days.forEach { day ->
                    Row(Modifier.fillMaxWidth().padding(top = 8.dp, start = 4.dp, end = 4.dp), horizontalArrangement = Arrangement.SpaceBetween) {
                        val label = Format.dayHeader(day.date, today)
                        Text(label, fontSize = 13.sp, fontWeight = FontWeight.SemiBold, color = Tokens.Muted)
                        if (day.spent > 0) Text("-" + Format.minor(day.spent), fontSize = 14.sp, fontWeight = FontWeight.SemiBold, color = Tokens.Out)
                    }
                    Panel {
                        Column {
                            day.rows.forEachIndexed { i, e ->
                                if (i > 0) Divider1()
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
        }
    }
}

@Composable
private fun Chip(text: String, selected: Boolean, onClick: () -> Unit) {
    Box(
        Modifier.heightIn(min = 40.dp)
            .background(if (selected) Tokens.AccentSoft else Tokens.Card, RoundedCornerShape(50))
            .border(1.dp, if (selected) Tokens.Accent else Tokens.Line, RoundedCornerShape(50))
            .clickable(role = Role.Button, onClick = onClick).padding(horizontal = 14.dp),
        contentAlignment = Alignment.Center,
    ) { Text(text, fontSize = 14.sp, fontWeight = FontWeight.Medium, color = if (selected) Tokens.Accent else Tokens.Muted) }
}
