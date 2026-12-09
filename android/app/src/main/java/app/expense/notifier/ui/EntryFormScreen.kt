package app.expense.notifier.ui

import android.widget.Toast
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Surface
import androidx.compose.material3.DatePicker
import androidx.compose.material3.DatePickerDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberDatePickerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.expense.notifier.api.ApiException
import app.expense.notifier.api.CategoryNode
import app.expense.notifier.api.EntryDetail
import app.expense.notifier.api.EntryDraft
import app.expense.notifier.api.Similar
import app.expense.notifier.api.addEntry
import app.expense.notifier.api.categories
import app.expense.notifier.api.deleteEntry
import app.expense.notifier.api.entryDetail
import app.expense.notifier.api.join
import app.expense.notifier.api.joinCandidates
import app.expense.notifier.api.unjoin
import app.expense.notifier.api.updateEntry
import kotlinx.coroutines.launch
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneOffset

/** Add a new entry, or edit the one with [entryId]. Calls [onDone] after saving, deleting or cancelling. */
@Composable
fun EntryFormScreen(vm: AppViewModel, entryId: String?, onDone: () -> Unit) {
    val editing = entryId != null
    var draft by remember(entryId) { mutableStateOf<EntryDraft?>(if (editing) null else EntryDraft(occurredOn = Format.today())) }
    var detail by remember(entryId) { mutableStateOf<EntryDetail?>(null) }
    var loadError by remember { mutableStateOf<String?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    var confirmDelete by remember { mutableStateOf(false) }
    var reloads by remember { mutableStateOf(0) }
    var picking by remember { mutableStateOf<List<Similar>?>(null) }
    var joining by remember { mutableStateOf<Similar?>(null) }
    var unlinking by remember { mutableStateOf<Similar?>(null) }
    val scope = rememberCoroutineScope()
    val context = LocalContext.current

    if (editing && draft == null) {
        LaunchedEffect(entryId, reloads) {
            try {
                val full = vm.call { entryDetail(entryId!!) }
                detail = full
                val e = full.entry
                draft = EntryDraft(e.direction, Format.plain(e.amountMinor), e.occurredOn, e.counterparty.orEmpty(), e.category.orEmpty(), e.note.orEmpty(), (e.payment ?: e.cardCheck?.takeIf { it == "card" || it == "transfer" }).orEmpty(),
                    countsNextMonth = e.countsIn != null, rememberCategory = full.rememberCategory)
            } catch (e: ApiException) {
                loadError = e.message
            }
        }
    }

    Column(Modifier.fillMaxSize().statusBarsPadding().imePadding().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        ScreenHeader(if (editing) "Edit entry" else "Add entry", onDone)
        loadError?.let { ErrorBox(it) }
        val d = draft
        if (d == null) {
            if (loadError == null) DelayedSpinner()
            return@Column
        }
        error?.let { ErrorBox(it) }
        Panel {
            Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
                EntryFields(vm, d) { draft = it }
                RememberCategorySwitch(d) { draft = it }
                AppButton(
                    if (editing) "Save changes" else "Save",
                    onClick = {
                        busy = true
                        error = null
                        scope.launch {
                            try {
                                if (editing) {
                                    vm.call { updateEntry(entryId!!, d) }
                                } else {
                                    val saved = vm.call { addEntry(d) }
                                    if (saved.duplicate) Toast.makeText(context, "Saved. Another entry with the same type, amount and date already exists.", Toast.LENGTH_LONG).show()
                                }
                                vm.changed()
                                onDone()
                            } catch (e: ApiException) {
                                error = e.message
                            } finally {
                                busy = false
                            }
                        }
                    },
                    modifier = Modifier.fillMaxWidth(), enabled = !busy && d.amount.isNotBlank(),
                )
                if (d.amount.isBlank()) Text("Enter an amount to save.", fontSize = 13.sp, color = Tokens.Muted)
                AppButton("Cancel", onDone, Modifier.fillMaxWidth(), kind = Kind.Ghost)
            }
        }
        detail?.takeIf { editing }?.let { full ->
            SamePaymentPanel(full.joined, onAdd = {
                scope.launch {
                    error = null
                    try { picking = vm.call { joinCandidates(entryId!!) } } catch (e: ApiException) { error = e.message }
                }
            }, onUnlink = { unlinking = it })
            SourcesPanel(full)
        }
        if (editing) AppButton("Delete this entry", { confirmDelete = true }, Modifier.fillMaxWidth(), kind = Kind.Danger)
    }

    fun changeJoin(block: suspend () -> Unit) = scope.launch {
        error = null
        try {
            block()
            vm.changed()
            draft = null
            reloads++
        } catch (e: ApiException) {
            error = e.message
        }
    }

    picking?.let { candidates ->
        AlertDialog(
            onDismissRequest = { picking = null },
            title = { Text("Add same payment") },
            text = {
                val today = remember { Format.today() }
                Column(Modifier.heightIn(max = 420.dp).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    if (candidates.isEmpty()) Text("No other entries within 2 days.", color = Tokens.Muted)
                    candidates.forEach { s ->
                        Surface(shape = RoundedCornerShape(10.dp), color = Tokens.Soft, modifier = Modifier.fillMaxWidth().clickable { picking = null; joining = s }) {
                            SimilarRow(s, today, Modifier.padding(10.dp))
                        }
                    }
                }
            },
            confirmButton = {},
            dismissButton = { TextButton(onClick = { picking = null }) { Text("Cancel") } },
        )
    }

    joining?.let { s ->
        AlertDialog(
            onDismissRequest = { joining = null },
            title = { Text("Same payment?") },
            text = {
                Text(
                    "\"${Format.payeeName(s.counterparty, s.cardCheck)}\" ${Format.signed(s.direction, s.amountMinor)} joins this entry and stops counting. " +
                        "This entry keeps its amount and takes its payee and category if it has none, and its note. Unsaved changes here are dropped.",
                )
            },
            confirmButton = { Button(onClick = { joining = null; changeJoin { vm.call { join(entryId!!, s.id) } } }) { Text("Yes, same payment") } },
            dismissButton = { TextButton(onClick = { joining = null }) { Text("Cancel") } },
        )
    }

    unlinking?.let { s ->
        AlertDialog(
            onDismissRequest = { unlinking = null },
            title = { Text("Unlink?") },
            text = { Text("\"${Format.payeeName(s.counterparty, s.cardCheck)}\" ${Format.signed(s.direction, s.amountMinor)} goes back to Review. This entry keeps its payee and note.") },
            confirmButton = { TextButton(onClick = { unlinking = null; changeJoin { vm.call { unjoin(entryId!!, s.id) } } }) { Text("Unlink") } },
            dismissButton = { TextButton(onClick = { unlinking = null }) { Text("Cancel") } },
        )
    }

    if (confirmDelete) {
        AlertDialog(
            onDismissRequest = { confirmDelete = false },
            title = { Text("Delete this entry?") },
            text = { draft?.let { Text((it.counterparty.ifBlank { "Unknown payee" }) + " · " + it.amount + " THB") } },
            confirmButton = {
                TextButton(onClick = {
                    confirmDelete = false
                    scope.launch {
                        try {
                            vm.call { deleteEntry(entryId!!) }
                            vm.changed()
                            onDone()
                        } catch (e: ApiException) {
                            error = e.message
                        }
                    }
                }) { Text("Delete", color = Tokens.Out) }
            },
            dismissButton = { TextButton(onClick = { confirmDelete = false }) { Text("Cancel") } },
        )
    }
}

@Composable
fun ScreenHeader(title: String, onBack: () -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        // The arrow is drawn 10 dp to the left of its 44 dp touch area, so it lines up with the page margin.
        Box(Modifier.size(44.dp).offset(x = (-16).dp).clickable(role = Role.Button, onClickLabel = "Back", onClick = onBack), contentAlignment = Alignment.Center) {
            Icon24(Ic.Back, Tokens.Text)
        }
        ScreenTitle(title)
    }
}

/** Expense / Income switch: the chosen side is lifted and coloured red or green, like the website's. */
@Composable
fun DirectionSwitch(direction: String, onChange: (String) -> Unit) {
    if (LocalExpenseOnly.current) return
    Segmented(listOf("expense" to "Expense", "income" to "Income"), direction, colorOf = { if (it == "income") Tokens.In else Tokens.Out }, onSelect = onChange)
}

/** A date field that opens the date picker. With [onClear] it is optional and shows a Clear button when filled. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun DateField(value: String, label: String = "Date", onClear: (() -> Unit)? = null, onChange: (String) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Labeled(label) {
        Box {
            OutlinedTextField(
                value = if (value.isEmpty()) "" else Format.longDate(value), onValueChange = {}, readOnly = true, singleLine = true,
                shape = RoundedCornerShape(12.dp), modifier = Modifier.fillMaxWidth(),
                placeholder = { Text("None") },
            )
            Box(Modifier.matchParentSize().clickable { open = true })
            if (onClear != null && value.isNotEmpty()) {
                TextButton(onClick = onClear, modifier = Modifier.align(Alignment.CenterEnd).padding(end = 4.dp)) { Text("Clear") }
            }
        }
    }
    if (open) {
        val initial = runCatching { LocalDate.parse(value).atStartOfDay().toInstant(ZoneOffset.UTC).toEpochMilli() }.getOrNull()
        val state = rememberDatePickerState(initialSelectedDateMillis = initial)
        DatePickerDialog(
            onDismissRequest = { open = false },
            confirmButton = {
                TextButton(onClick = {
                    state.selectedDateMillis?.let { onChange(Instant.ofEpochMilli(it).atZone(ZoneOffset.UTC).toLocalDate().toString()) }
                    open = false
                }) { Text("OK") }
            },
            dismissButton = { TextButton(onClick = { open = false }) { Text("Cancel") } },
        ) { DatePicker(state) }
    }
}

/** A category drop-down for [direction], each category with its colour dot. */
@Composable
fun CategoryPicker(vm: AppViewModel, direction: String?, value: String, label: String, allowAny: Boolean = false, onChange: (String) -> Unit) {
    val loader = rememberLoader(vm, value) { categories(value) }
    var open by remember { mutableStateOf(false) }
    val groups: List<CategoryNode> = (loader.state as? Load.Ready)?.value.orEmpty().filter { direction == null || it.direction == direction }
    Labeled(label) { Box {
        OutlinedTextField(
            value = if (value.isEmpty()) (if (allowAny) "Any category" else "No category") else Format.capFirst(value),
            onValueChange = {}, readOnly = true, singleLine = true,
            shape = RoundedCornerShape(12.dp), modifier = Modifier.fillMaxWidth(),
            trailingIcon = { Icon24(Ic.Next, Tokens.Muted, 16.dp, Modifier.padding(end = 4.dp).rotate(90f)) },
        )
        Box(Modifier.matchParentSize().clickable { open = true })
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            DropdownMenuItem(text = { Text(if (allowAny) "Any category" else "No category") }, onClick = { onChange(""); open = false })
            groups.forEach { g ->
                DropdownMenuItem(
                    leadingIcon = { ColorDot(g.color, 12.dp) },
                    text = { Text(Format.capFirst(g.name)) },
                    onClick = { onChange(g.name); open = false },
                )
            }
        }
    } }
}

/** "Always use this category for <payee>": on saving, every entry of that payee gets the category, and new ones arrive with it. */
@Composable
fun RememberCategorySwitch(d: EntryDraft, onChange: (EntryDraft) -> Unit) {
    val usable = d.counterparty.isNotBlank() && d.category.isNotBlank()
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        Switch(checked = usable && d.rememberCategory == true, enabled = usable, onCheckedChange = { onChange(d.copy(rememberCategory = it)) })
        Text(
            if (usable) "Always use this category for ${d.counterparty.trim()}" else "Always use this category for this payee (needs a payee and a category)",
            color = if (usable) Tokens.Text else Tokens.Muted, fontSize = 14.sp,
        )
    }
}

/** The fields of an entry: type switch, amount, date, payee, category and note. Used by Add/Edit, receipts and mails. */
@Composable
fun EntryFields(vm: AppViewModel, d: EntryDraft, onChange: (EntryDraft) -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
        DirectionSwitch(d.direction) { onChange(d.copy(direction = it, category = "")) }
        Labeled("Amount (THB)") {
            OutlinedTextField(
                value = d.amount, onValueChange = { onChange(d.copy(amount = it)) },
                placeholder = { Text("0.00", fontSize = 28.sp, fontWeight = FontWeight.Bold, color = Color(0xFF94A3B8)) },
                textStyle = androidx.compose.ui.text.TextStyle(fontSize = 28.sp, fontWeight = FontWeight.Bold),
                singleLine = true, shape = RoundedCornerShape(12.dp), modifier = Modifier.fillMaxWidth(),
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
            )
        }
        DateField(d.occurredOn) { onChange(d.copy(occurredOn = it)) }
        Labeled("Payee / source (optional)") {
            OutlinedTextField(
                value = d.counterparty, onValueChange = { onChange(d.copy(counterparty = it)) },
                singleLine = true, shape = RoundedCornerShape(12.dp), modifier = Modifier.fillMaxWidth(),
            )
        }
        CategoryPicker(vm, d.direction, d.category, label = "Category (optional)") { onChange(d.copy(category = it)) }
        if (d.direction == "income") {
            Labeled("Counts in") {
                Segmented(listOf("" to "Month received", "next" to "Next month"), if (d.countsNextMonth) "next" else "") {
                    onChange(d.copy(countsNextMonth = it == "next"))
                }
            }
        }
        Labeled("Paid by (optional)") {
            Segmented(listOf("" to "Not set", "card" to "Card", "cash" to "Cash", "transfer" to "Transfer"), if (d.payment == "qr") "transfer" else d.payment) { onChange(d.copy(payment = it)) }
        }
        Labeled("Note (optional)") {
            OutlinedTextField(
                value = d.note, onValueChange = { onChange(d.copy(note = it)) },
                minLines = 2, maxLines = 4, shape = RoundedCornerShape(12.dp), modifier = Modifier.fillMaxWidth(),
            )
        }
    }
}

/** One candidate or joined entry: payee and amount, then day, state and sources. */
@Composable
private fun SimilarRow(s: Similar, today: String, modifier: Modifier = Modifier) {
    Column(modifier, verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(Format.payeeName(s.counterparty, s.cardCheck), Modifier.weight(1f), fontWeight = FontWeight.SemiBold, color = Tokens.Text)
            Text(Format.signed(s.direction, s.amountMinor), fontWeight = FontWeight.SemiBold, color = if (s.direction == "income") Tokens.In else Tokens.Out)
        }
        Text(
            Format.dayAndTime(s.occurredOn, today, s.time) + (if (s.sources.isNotEmpty()) " · From: " + s.sources.joinToString(", ") else ""),
            fontSize = 14.sp, color = Tokens.Muted,
        )
    }
}

/** Receipts or entries the owner joined into this payment (any amount), each can be unlinked. */
@Composable
private fun SamePaymentPanel(joined: List<Similar>, onAdd: () -> Unit, onUnlink: (Similar) -> Unit) {
    val today = remember { Format.today() }
    Panel {
        Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
            SectionTitle("Same payment")
            if (joined.isEmpty()) Text("Join receipts that belong to this payment, for example two shop receipts for one bank charge. This entry keeps its amount.", fontSize = 14.sp, color = Tokens.Muted)
            joined.forEach { s ->
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    SimilarRow(s, today, Modifier.weight(1f))
                    AppButton("Unlink", { onUnlink(s) }, kind = Kind.Outline, small = true)
                }
            }
            AppButton("Add same payment…", onAdd, Modifier.fillMaxWidth(), kind = Kind.Outline, small = true)
        }
    }
}

/** Read-only: every source this entry was built from, then its reference. Only shown when an entry is opened. */
@Composable
private fun SourcesPanel(d: EntryDetail) {
    Panel {
        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            SectionTitle("Where this came from")
            d.sources.forEach { s ->
                Row(horizontalArrangement = Arrangement.SpaceBetween, modifier = Modifier.fillMaxWidth()) {
                    Text(s.label, color = Tokens.Text)
                    Format.sourceTime(s.at)?.let { Text(it, fontSize = 14.sp, color = Tokens.Muted) }
                }
            }
            d.time?.let { Text("Transaction time $it", fontSize = 14.sp, color = Tokens.Muted) }
            d.ref?.let {
                androidx.compose.foundation.text.selection.SelectionContainer {
                    Text("Ref $it", fontSize = 13.sp, color = Tokens.Muted)
                }
            }
        }
    }
}
