package app.expense.notifier.ui

import android.widget.Toast
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.expense.notifier.api.ApiException
import app.expense.notifier.api.Rule
import app.expense.notifier.api.RuleDraft
import app.expense.notifier.api.addRule
import app.expense.notifier.api.deleteRule
import app.expense.notifier.api.pauseRule
import app.expense.notifier.api.rules
import app.expense.notifier.api.runRules
import kotlinx.coroutines.launch

/** Rules that create an entry on each due date: rent, subscriptions, salary. */
@Composable
fun RecurringScreen(vm: AppViewModel, onBack: () -> Unit) {
    val loader = rememberLoader(vm, Unit) { rules() }
    val scope = rememberCoroutineScope()
    val context = LocalContext.current
    var problem by remember { mutableStateOf<String?>(null) }
    var deleting by remember { mutableStateOf<Rule?>(null) }

    fun act(after: () -> Unit = {}, block: suspend () -> String?) = scope.launch {
        problem = null
        try {
            block()?.let { Toast.makeText(context, it, Toast.LENGTH_LONG).show() }
            vm.changed()
            after()
        } catch (e: ApiException) {
            problem = e.message
        }
    }

    fun created(n: Int) = if (n > 0) "$n ${if (n == 1) "entry" else "entries"} created, see Review." else null

    Column(
        Modifier.fillMaxSize().statusBarsPadding().imePadding().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        ScreenHeader("Recurring entries", onBack)
        HelpText(
            "A rule creates an entry on each due date, for things like rent, subscriptions or salary. New entries wait in Review unless you tick \"Confirm automatically\". " +
                "Dates that fall on a day a month does not have (the 31st) use the last day of that month.",
        )
        problem?.let { ErrorBox(it) }
        LoadView(loader) { data ->
            if (data.rules.isEmpty()) {
                Panel {
                    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        Text("No rules yet", fontWeight = FontWeight.SemiBold, color = Tokens.Text)
                        Text("Add one below: rent, a subscription or salary.", fontSize = 14.sp, color = Tokens.Muted)
                    }
                }
            }
            data.rules.forEach { r ->
                Panel {
                    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                            Column(Modifier.weight(1f)) {
                                Text(r.counterparty ?: r.category?.let { Format.capFirst(it) } ?: "Unknown payee", fontWeight = FontWeight.SemiBold, color = if (r.active) Tokens.Text else Tokens.Muted)
                                Text(
                                    "${r.frequency} from ${r.startDate}" + (r.endDate?.let { " to $it" } ?: "") + (r.category?.let { " · ${Format.capFirst(it)}" } ?: ""),
                                    fontSize = 14.sp, color = Tokens.Muted,
                                )
                                Text(
                                    (if (!r.active) "Paused" else r.next?.let { "Next: $it" } ?: "Finished") + (if (r.waitForCharge) " · waits for the charge" else if (r.autoConfirm) " · confirms itself" else ""),
                                    fontSize = 14.sp, color = Tokens.Muted,
                                )
                            }
                            Text(Format.signed(r.direction, r.amountMinor), fontWeight = FontWeight.SemiBold, color = if (r.direction == "income") Tokens.In else Tokens.Out)
                        }
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            AppButton(if (r.active) "Pause" else "Resume", { act { vm.call { pauseRule(r.id, !r.active) }; null } }, kind = Kind.Ghost, small = true)
                            AppButton("Delete", { deleting = r }, kind = Kind.Danger, small = true)
                        }
                    }
                }
            }
            if (data.rules.isNotEmpty()) {
                AppButton("Create due entries now", { act { vm.call { runRules() }.let { created(it) ?: "Nothing is due." } } }, Modifier.fillMaxWidth(), kind = Kind.Outline)
                Text("This also runs by itself every night.", fontSize = 14.sp, color = Tokens.Muted)
            }
            AddRule(vm, data.today) { draft, reset -> act(reset) { created(vm.call { addRule(draft) }).let { "Rule saved." + (if (it != null) " $it" else "") } } }
        }
    }

    deleting?.let { r ->
        AlertDialog(
            onDismissRequest = { deleting = null },
            title = { Text("Delete this rule?") },
            text = { Text("Entries it already created are kept.") },
            confirmButton = { TextButton(onClick = { deleting = null; act { vm.call { deleteRule(r.id) }; null } }) { Text("Delete", color = Tokens.Out) } },
            dismissButton = { TextButton(onClick = { deleting = null }) { Text("Cancel") } },
        )
    }
}

@Composable
private fun AddRule(vm: AppViewModel, today: String, onSave: (RuleDraft, () -> Unit) -> Unit) {
    var d by remember { mutableStateOf(RuleDraft(startDate = today)) }
    Panel {
        Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
            SectionTitle("Add a rule")
            DirectionSwitch(d.direction) { d = d.copy(direction = it, category = "") }
            Labeled("Amount (THB)") {
                OutlinedTextField(
                    value = d.amount, onValueChange = { d = d.copy(amount = it) }, placeholder = { Text("0.00") }, singleLine = true,
                    shape = RoundedCornerShape(12.dp), modifier = Modifier.fillMaxWidth(),
                    keyboardOptions = androidx.compose.foundation.text.KeyboardOptions(keyboardType = KeyboardType.Decimal),
                )
            }
            Labeled("Payee / source (optional)") {
                OutlinedTextField(
                    value = d.counterparty, onValueChange = { d = d.copy(counterparty = it) }, singleLine = true,
                    shape = RoundedCornerShape(12.dp), modifier = Modifier.fillMaxWidth(),
                )
            }
            CategoryPicker(vm, d.direction, d.category, label = "Category (optional)") { d = d.copy(category = it) }
            SelectField("Repeats", Format.capFirst(d.frequency), listOf("weekly", "monthly", "yearly").map { it to Format.capFirst(it) }) { d = d.copy(frequency = it) }
            DateField(d.startDate, label = "First date") { d = d.copy(startDate = it) }
            DateField(d.endDate, label = "Last date (optional)", onClear = { d = d.copy(endDate = "") }) { d = d.copy(endDate = it) }
            Labeled("Note (optional)") {
                OutlinedTextField(
                    value = d.note, onValueChange = { d = d.copy(note = it) }, minLines = 2, maxLines = 4,
                    shape = RoundedCornerShape(12.dp), modifier = Modifier.fillMaxWidth(),
                )
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                Checkbox(checked = d.autoConfirm, onCheckedChange = { d = d.copy(autoConfirm = it) })
                Text("Confirm automatically (skip Review)", color = Tokens.Text)
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                Checkbox(checked = d.waitForCharge, onCheckedChange = { d = d.copy(waitForCharge = it) })
                Column {
                    Text("Wait for the bank charge", color = Tokens.Text)
                    Text("The real payment fills it in. Same payee: joined by itself; amount only: you confirm in Review.", fontSize = 13.sp, color = Tokens.Muted)
                }
            }
            AppButton("Save rule", { onSave(d) { d = RuleDraft(startDate = today) } }, Modifier.fillMaxWidth(), enabled = d.amount.isNotBlank())
            if (d.amount.isBlank()) Text("Enter an amount to save.", fontSize = 13.sp, color = Tokens.Muted)
        }
    }
}
