package app.expense.notifier.ui

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.FileProvider
import app.expense.notifier.api.ApiException
import app.expense.notifier.api.EntryDraft
import app.expense.notifier.api.Reading
import app.expense.notifier.api.discardInbox
import app.expense.notifier.api.discardReceipt
import app.expense.notifier.api.inbox
import app.expense.notifier.api.receipt
import app.expense.notifier.api.receiptImage
import app.expense.notifier.api.receipts
import app.expense.notifier.api.saveInbox
import app.expense.notifier.api.saveReceipt
import app.expense.notifier.api.uploadReceipt
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.util.UUID

/** Take or choose a photo of a receipt or payment slip; the tracker reads it and you check the result. */
@Composable
fun ReceiptScreen(vm: AppViewModel, onBack: () -> Unit, onOpen: (String) -> Unit, onAdd: () -> Unit = {}, onImport: () -> Unit = {}) {
    val loader = rememberLoader(vm, Unit) { receipts() }
    val scope = rememberCoroutineScope()
    val context = LocalContext.current
    var busy by remember { mutableStateOf(false) }
    var problem by remember { mutableStateOf<String?>(null) }

    fun send(uri: Uri) {
        busy = true
        problem = null
        scope.launch {
            try {
                val jpeg = withContext(Dispatchers.IO) { ImagePrep.jpeg(context, uri) } ?: throw ApiException(400, "That file is not a picture this app can read.")
                val id = vm.call { uploadReceipt(jpeg) }
                vm.changed()
                onOpen(id)
            } catch (e: ApiException) {
                problem = e.message
            } finally {
                busy = false
            }
        }
    }

    val pick = rememberLauncherForActivityResult(ActivityResultContracts.GetContent()) { uri -> if (uri != null) send(uri) }
    var pendingShot by remember { mutableStateOf<Uri?>(null) }
    val shoot = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { ok ->
        val shot = pendingShot
        if (ok && shot != null) send(shot)
    }

    Column(
        Modifier.fillMaxSize().statusBarsPadding().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        ScreenHeader("Receipt photo", onBack)
        problem?.let { ErrorBox(it) }
        LoadView(loader) { info ->
            if (info.disabled != null) {
                // Not an error: the feature is simply off. Say so, and say what to do meanwhile.
                Banner(info.disabled)
                Panel {
                    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        Text("Until it is on, you can", fontWeight = FontWeight.SemiBold, color = Tokens.Text)
                        AppButton("Add an entry by hand", onAdd, Modifier.fillMaxWidth())
                        AppButton("Import a statement", onImport, Modifier.fillMaxWidth(), kind = Kind.Outline)
                    }
                }
            } else {
                Panel {
                    Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                        Text("Photo of a receipt or payment slip", fontWeight = FontWeight.Medium, color = Tokens.Text)
                        if (busy) {
                            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                                CircularProgressIndicator(Modifier.padding(4.dp), strokeWidth = 2.dp)
                                Text("Reading the receipt. This takes up to 20 seconds.", color = Tokens.Muted)
                            }
                        } else {
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                AppButton("Take photo", {
                                    val file = File(context.cacheDir, "receipts/${UUID.randomUUID()}.jpg").also { it.parentFile?.mkdirs() }
                                    val uri = FileProvider.getUriForFile(context, context.packageName + ".files", file)
                                    pendingShot = uri
                                    shoot.launch(uri)
                                }, Modifier.weight(1f))
                                AppButton("Choose photo", { pick.launch("image/*") }, Modifier.weight(1f), kind = Kind.Outline)
                            }
                        }
                        Text(
                            "The photo is cleaned of location data and read by the reader. You check the result before anything is saved, and the photo is deleted afterwards.",
                            fontSize = 14.sp, color = Tokens.Muted,
                        )
                    }
                }
            }
            if (info.pending.isNotEmpty()) {
                SectionTitle("Waiting for your check")
                info.pending.forEach { p ->
                    Panel {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text("Receipt from " + p.createdAt.take(16).replace('T', ' ') + " UTC", Modifier.weight(1f), color = Tokens.Text)
                            AppButton("Review", { onOpen(p.id) }, kind = Kind.Outline, small = true)
                        }
                    }
                }
            }
        }
    }
}

/** Check what the reader found on a receipt, fix it, then save or discard. */
@Composable
fun ReceiptReviewScreen(vm: AppViewModel, id: String, onDone: () -> Unit, onSaved: () -> Unit) {
    val loader = rememberLoader(vm, id) { receipt(id) }
    val image by produceState<Bitmap?>(null, id) {
        value = try {
            val bytes = vm.call { receiptImage(id) }
            withContext(Dispatchers.IO) { BitmapFactory.decodeByteArray(bytes, 0, bytes.size) }
        } catch (e: ApiException) {
            null
        }
    }
    ReadingForm(
        vm, loader, title = "Check receipt", image = image, onDone = onDone,
        onSave = { draft -> vm.call { saveReceipt(id, draft) }.also { onSaved() }.duplicate },
        onDiscard = { vm.call { discardReceipt(id) } },
    )
}

/** Complete the details of a mail the reader could not finish. */
@Composable
fun InboxScreen(vm: AppViewModel, id: String, onDone: () -> Unit) {
    val loader = rememberLoader(vm, id) { inbox(id) }
    ReadingForm(
        vm, loader, title = "Complete details", image = null, onDone = onDone,
        onSave = { draft -> vm.call { saveInbox(id, draft) }; false },
        onDiscard = { vm.call { discardInbox(id) } },
    )
}

/**
 * The form shared by receipts and mails: a picture (receipts), what looked doubtful, the fields, and Save / Discard.
 * [onSave] returns true when an entry with the same type, amount and date already exists.
 */
@Composable
private fun ReadingForm(
    vm: AppViewModel,
    loader: Loader<Reading>,
    title: String,
    image: Bitmap?,
    onDone: () -> Unit,
    onSave: suspend (EntryDraft) -> Boolean,
    onDiscard: suspend () -> Unit,
) {
    val scope = rememberCoroutineScope()
    val context = LocalContext.current
    var draft by remember(loader) { mutableStateOf<EntryDraft?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    var confirmDiscard by remember { mutableStateOf(false) }
    val reading = (loader.state as? Load.Ready)?.value
    LaunchedEffect(reading?.id) { if (reading != null && draft == null) draft = reading.draft }

    Column(
        Modifier.fillMaxSize().statusBarsPadding().imePadding().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        ScreenHeader(title, onDone)
        if (reading == null) LoadView(loader) { }
        val d = draft
        if (reading != null && d != null) {
            reading.title?.let { Text(it, fontWeight = FontWeight.SemiBold, color = Tokens.Text) }
            image?.let {
                Image(
                    bitmap = it.asImageBitmap(), contentDescription = "The photo", contentScale = ContentScale.Fit,
                    modifier = Modifier.fillMaxWidth().heightIn(max = 320.dp).background(Tokens.Card, RoundedCornerShape(12.dp)),
                )
            }
            if (reading.warnings.isNotEmpty()) {
                Banner("Check these: " + reading.warnings.joinToString("; ") { it.trimEnd('.') } + ". " + reading.reason)
            } else if (reading.reason.isNotBlank()) {
                Text("Reader note: " + reading.reason, fontSize = 14.sp, color = Tokens.Muted)
            }
            error?.let { ErrorBox(it) }
            Panel {
                Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
                    EntryFields(vm, d) { draft = it }
                    AppButton(
                        "Save",
                        {
                            busy = true
                            error = null
                            scope.launch {
                                try {
                                    if (onSave(d)) Toast.makeText(context, "Saved. Another entry with the same type, amount and date already exists.", Toast.LENGTH_LONG).show()
                                    vm.changed()
                                    onDone()
                                } catch (e: ApiException) {
                                    error = e.message
                                } finally {
                                    busy = false
                                }
                            }
                        },
                        Modifier.fillMaxWidth(), enabled = !busy && d.amount.isNotBlank(),
                    )
                    AppButton("Discard", { confirmDiscard = true }, Modifier.fillMaxWidth(), kind = Kind.Danger)
                }
            }
        }
    }

    if (confirmDiscard) {
        AlertDialog(
            onDismissRequest = { confirmDiscard = false },
            title = { Text("Discard this?") },
            confirmButton = {
                TextButton(onClick = {
                    confirmDiscard = false
                    scope.launch {
                        try {
                            onDiscard()
                            vm.changed()
                            onDone()
                        } catch (e: ApiException) {
                            error = e.message
                        }
                    }
                }) { Text("Discard", color = Tokens.Out) }
            },
            dismissButton = { TextButton(onClick = { confirmDiscard = false }) { Text("Cancel") } },
        )
    }
}
