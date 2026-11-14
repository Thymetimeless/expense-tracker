package app.expense.notifier.ui

import androidx.compose.foundation.layout.heightIn
import android.net.Uri
import android.provider.OpenableColumns
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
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
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.expense.notifier.api.ApiException
import app.expense.notifier.api.ColumnMapping
import app.expense.notifier.api.ImportDone
import app.expense.notifier.api.ImportMapping
import app.expense.notifier.api.ImportView
import app.expense.notifier.api.confirmImport
import app.expense.notifier.api.importView
import app.expense.notifier.api.imports
import app.expense.notifier.api.runImport
import app.expense.notifier.api.undoImport
import app.expense.notifier.api.uploadImport
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

private const val MAX_BYTES = 5 * 1024 * 1024

/** Upload a bank or card statement (CSV, Excel or PDF) and see the imports done so far. */
@Composable
fun ImportScreen(vm: AppViewModel, onBack: () -> Unit, onOpen: (String) -> Unit) {
    val loader = rememberLoader(vm, Unit) { imports() }
    val scope = rememberCoroutineScope()
    val context = LocalContext.current
    var password by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var problem by remember { mutableStateOf<String?>(null) }
    var how by remember { mutableStateOf(false) }

    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri: Uri? ->
        if (uri == null) return@rememberLauncherForActivityResult
        busy = true
        problem = null
        scope.launch {
            try {
                val (name, bytes) = withContext(Dispatchers.IO) { readFile(context, uri) }
                if (bytes.size > MAX_BYTES) throw ApiException(400, "That file is bigger than 5 MB.")
                val id = vm.call { uploadImport(name, bytes, password) }
                vm.changed()
                onOpen(id)
            } catch (e: ApiException) {
                problem = e.message
            } catch (e: java.io.IOException) {
                problem = "The file could not be read."
            } finally {
                busy = false
            }
        }
    }

    Column(
        Modifier.fillMaxSize().statusBarsPadding().imePadding().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        ScreenHeader("Import a statement", onBack)
        problem?.let { ErrorBox(it) }
        Panel {
            Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Text("Choose a bank or card statement: .csv, .xlsx or .pdf, up to 5 MB.", fontSize = 14.sp, color = Tokens.Muted)
                Labeled("PDF password (only for a PDF)") {
                    OutlinedTextField(
                        value = password, onValueChange = { password = it },
                        placeholder = { Text("Leave empty for CSV and Excel") }, singleLine = true, shape = RoundedCornerShape(12.dp),
                        visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth(),
                    )
                }
                if (busy) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        CircularProgressIndicator(Modifier.padding(4.dp), strokeWidth = 2.dp)
                        Text("Reading the file...", color = Tokens.Muted)
                    }
                } else {
                    AppButton("Choose file and upload", { pick.launch(arrayOf("*/*")) }, Modifier.fillMaxWidth())
                }
                Text(
                    if (how) "K PLUS and TrueMoney PDFs are recognised: every row is checked against the printed balance, and moves between your own accounts (such as TrueMoney top-ups) are left out so nothing is counted twice. " +
                        "For other files you choose which column is the date, the amount and so on. Nothing is saved until then. Imported rows wait in Review, and rows that look like entries you already have are flagged. " +
                        "Neither the file nor the password is kept."
                    else "How it works",
                    fontSize = 14.sp, color = if (how) Tokens.Muted else Tokens.Accent, fontWeight = if (how) FontWeight.Normal else FontWeight.Medium,
                    modifier = Modifier.heightIn(min = 44.dp).clickable { how = !how }.padding(vertical = 12.dp),
                )
            }
        }
        LoadView(loader) { batches ->
            if (batches.isNotEmpty()) {
                SectionTitle("Recent imports")
                batches.forEach { b ->
                    Panel {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Column(Modifier.weight(1f)) {
                                Text(b.filename ?: "statement", fontWeight = FontWeight.SemiBold, color = Tokens.Text)
                                Text(
                                    b.createdAt.take(16).replace('T', ' ') + " UTC · " + when {
                                        b.status == "mapping" -> "not finished"
                                        b.status == "undone" -> "undone"
                                        b.created != null -> "${b.created} added, ${b.duplicates ?: 0} duplicates"
                                        else -> "done"
                                    },
                                    fontSize = 14.sp, color = Tokens.Muted,
                                )
                            }
                            AppButton(if (b.status == "mapping") "Continue" else "Open", { onOpen(b.id) }, kind = Kind.Outline, small = true)
                        }
                    }
                }
            }
        }
    }
}

private fun readFile(context: android.content.Context, uri: Uri): Pair<String, ByteArray> {
    val name = context.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
        if (c.moveToFirst()) c.getString(0) else null
    } ?: "statement"
    val bytes = context.contentResolver.openInputStream(uri)?.use { it.readBytes() } ?: throw java.io.IOException("no data")
    return name to bytes
}

/** One import: choose how its columns are read, or see what it created and confirm or undo it. */
@Composable
fun ImportDetailScreen(vm: AppViewModel, id: String, onBack: () -> Unit, onReview: () -> Unit) {
    var preset by remember { mutableStateOf<Long?>(null) }
    val loader = rememberLoader(vm, id to preset) { importView(id, preset) }
    Column(
        Modifier.fillMaxSize().statusBarsPadding().imePadding().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        ScreenHeader("Import", onBack)
        LoadView(loader) { view ->
            when (view) {
                is ImportView.Mapping -> MappingForm(vm, id, view.value, onPreset = { preset = it }, onRan = { loader.reload() })
                is ImportView.Done -> DoneView(vm, id, view.value, onReview)
            }
        }
    }
}

private val DATE_ORDERS = listOf("auto" to "Detect automatically", "dmy" to "Day first (31/12/2026)", "mdy" to "Month first (12/31/2026)", "ymd" to "Year first (2026-12-31)")

@Composable
private fun MappingForm(vm: AppViewModel, id: String, m: ImportMapping, onPreset: (Long) -> Unit, onRan: () -> Unit) {
    var map by remember(m) { mutableStateOf(m.mapping) }
    var presetName by remember { mutableStateOf("") }
    var error by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    val context = LocalContext.current

    // Column names come from the first row when it is a header; the user can switch that, so they are worked out here.
    val columns = m.columns.map { c ->
        val header = if (map.hasHeader) m.preview.firstOrNull()?.getOrNull(c.index)?.take(40).orEmpty() else ""
        c.index to "Column ${c.index + 1}" + if (header.isNotEmpty()) ": $header" else ""
    }
    fun label(index: Int?) = columns.firstOrNull { it.first == index }?.second ?: "None"
    val required: List<Pair<Int?, String>> = columns.map { (i, l) -> i to l }
    val optional: List<Pair<Int?, String>> = listOf<Pair<Int?, String>>(null to "None") + required

    Text("File: ${m.filename ?: "statement"} · ${m.totalRows} rows", color = Tokens.Muted)
    Panel(padding = 8) {
        Column(Modifier.horizontalScroll(rememberScrollState())) {
            m.preview.forEachIndexed { r, row ->
                Row {
                    row.forEachIndexed { c, cell ->
                        Text(
                            cell.take(30), fontSize = 12.sp, maxLines = 1,
                            fontWeight = if (r == 0 && map.hasHeader) FontWeight.SemiBold else FontWeight.Normal,
                            color = if (r == 0 && map.hasHeader) Tokens.Muted else Tokens.Text,
                            modifier = Modifier.width(110.dp).background(if (r == 0 && map.hasHeader) Tokens.Soft else Tokens.Card).padding(horizontal = 6.dp, vertical = 4.dp),
                        )
                    }
                }
            }
        }
    }
    error?.let { ErrorBox(it) }
    Panel {
        Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
            if (m.presets.isNotEmpty()) {
                SelectField("Load a saved layout", "Choose...", m.presets.map { it.id to it.name }) { onPreset(it) }
            }
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                Switch(checked = map.hasHeader, onCheckedChange = { map = map.copy(hasHeader = it) })
                Text("The first row holds column names", color = Tokens.Text)
            }
            SelectField("Date column", label(map.dateCol).takeIf { map.dateCol != null } ?: "Choose...", required) { map = map.copy(dateCol = it) }
            SelectField("Description column", label(map.descriptionCol), optional) { map = map.copy(descriptionCol = it) }
            SelectField("Reference column", label(map.refCol), optional) { map = map.copy(refCol = it) }
            SelectField(
                "Amounts", if (map.amountMode == "signed") "One amount column" else "Separate debit and credit columns",
                listOf("signed" to "One amount column", "split" to "Separate debit and credit columns"),
            ) { map = map.copy(amountMode = it) }
            if (map.amountMode == "signed") {
                SelectField("Amount column", label(map.amountCol).takeIf { map.amountCol != null } ?: "Choose...", required) { map = map.copy(amountCol = it) }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Checkbox(checked = map.negativeIsExpense, onCheckedChange = { map = map.copy(negativeIsExpense = it) })
                    Text("Negative amounts are expenses (bank account). Untick for a card statement.", fontSize = 14.sp, color = Tokens.Text, modifier = Modifier.weight(1f))
                }
            } else {
                SelectField("Debit column (money out)", label(map.debitCol), optional) { map = map.copy(debitCol = it) }
                SelectField("Credit column (money in)", label(map.creditCol), optional) { map = map.copy(creditCol = it) }
            }
            SelectField("Date order", DATE_ORDERS.first { it.first == map.dateOrder }.second, DATE_ORDERS) { map = map.copy(dateOrder = it) }
            OutlinedTextField(
                value = presetName, onValueChange = { presetName = it }, label = { Text("Save this layout as (optional)") }, singleLine = true,
                shape = RoundedCornerShape(12.dp), modifier = Modifier.fillMaxWidth(),
            )
            AppButton(
                if (busy) "Importing..." else "Import ${m.totalRows} rows",
                {
                    busy = true
                    error = null
                    scope.launch {
                        try {
                            val r = vm.call { runImport(id, map, presetName) }
                            vm.changed()
                            Toast.makeText(context, "${r.created} added, ${r.duplicates} duplicates skipped.", Toast.LENGTH_LONG).show()
                            onRan()
                        } catch (e: ApiException) {
                            error = e.message
                        } finally {
                            busy = false
                        }
                    }
                },
                Modifier.fillMaxWidth(), enabled = !busy && map.dateCol != null && (if (map.amountMode == "signed") map.amountCol != null else map.debitCol != null || map.creditCol != null),
            )
        }
    }
}

@Composable
private fun DoneView(vm: AppViewModel, id: String, d: ImportDone, onReview: () -> Unit) {
    val scope = rememberCoroutineScope()
    var error by remember { mutableStateOf<String?>(null) }
    var confirmUndo by remember { mutableStateOf(false) }
    val r = d.result
    error?.let { ErrorBox(it) }
    Panel {
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            SectionTitle(d.filename ?: "Import")
            if (d.status == "undone") Text("This import was undone.", color = Tokens.Muted)
            Text("${r.created} added and waiting in Review", fontWeight = FontWeight.SemiBold, color = Tokens.Text)
            if (r.flagged > 0) Text("${r.flagged} look like entries you already have and are flagged", color = Tokens.Warn)
            if (r.duplicates > 0) Text("${r.duplicates} skipped as duplicates", color = Tokens.Muted)
            if (r.merged > 0) Text("${r.merged} joined entries you already had", color = Tokens.Muted)
            if (r.amountDiffers.isNotEmpty()) {
                Text("${r.amountDiffers.size} kept the amount you changed (not added again):", color = Tokens.Warn)
                r.amountDiffers.forEach { Text(it, fontSize = 13.sp, color = Tokens.Muted) }
            }
            if (r.offset > 0) Text("${r.offset} refunds matched to their payments", color = Tokens.Muted)
            if (r.leftOut > 0) Text("${r.leftOut} moves between your own accounts kept but not counted", color = Tokens.Muted)
            if (r.skipped > 0) {
                Text("${r.skipped} rows could not be read", color = Tokens.Muted)
                r.skippedExamples.forEach { Text(it, fontSize = 13.sp, color = Tokens.Muted) }
            }
            Text("${d.waiting} still waiting, ${d.clean} without a duplicate flag", color = Tokens.Muted, modifier = Modifier.padding(top = 4.dp))
        }
    }
    if (d.clean > 0) {
        AppButton("Confirm the ${d.clean} without a flag", {
            scope.launch {
                try {
                    vm.call { confirmImport(id) }
                    vm.changed()
                } catch (e: ApiException) {
                    error = e.message
                }
            }
        }, Modifier.fillMaxWidth())
    }
    AppButton("Open Review", onReview, Modifier.fillMaxWidth(), kind = Kind.Outline)
    if (d.status == "done" && d.waiting > 0) AppButton("Undo this import", { confirmUndo = true }, Modifier.fillMaxWidth(), kind = Kind.Danger)

    if (confirmUndo) {
        AlertDialog(
            onDismissRequest = { confirmUndo = false },
            title = { Text("Undo this import?") },
            text = { Text("Entries that are still waiting are removed. Confirmed ones stay.") },
            confirmButton = {
                TextButton(onClick = {
                    confirmUndo = false
                    scope.launch {
                        try {
                            vm.call { undoImport(id) }
                            vm.changed()
                        } catch (e: ApiException) {
                            error = e.message
                        }
                    }
                }) { Text("Undo", color = Tokens.Out) }
            },
            dismissButton = { TextButton(onClick = { confirmUndo = false }) { Text("Cancel") } },
        )
    }
}
