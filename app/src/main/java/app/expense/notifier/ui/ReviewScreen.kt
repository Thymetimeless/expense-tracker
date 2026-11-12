package app.expense.notifier.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Surface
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
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.expense.notifier.api.ApiException
import app.expense.notifier.api.ReviewItem
import app.expense.notifier.api.confirm
import app.expense.notifier.api.confirmAll
import app.expense.notifier.api.merge
import app.expense.notifier.api.reject
import app.expense.notifier.api.review
import kotlinx.coroutines.launch

/** Entries captured from mail, notifications, photos and imports, waiting for a yes or no. */
@Composable
fun ReviewScreen(vm: AppViewModel, onEdit: (String) -> Unit, onComplete: (String) -> Unit) {
    val loader = rememberLoader(vm, Unit) { review() }
    val scope = rememberCoroutineScope()
    var problem by remember { mutableStateOf<String?>(null) }
    var rejecting by remember { mutableStateOf<ReviewItem?>(null) }
    var askAll by remember { mutableStateOf(0) }
    var askSkipped by remember { mutableStateOf(0) }
    val today = remember { Format.today() }

    fun act(block: suspend () -> Unit) = scope.launch {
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
        ScreenTitle("Review")
        problem?.let { ErrorBox(it) }
        LoadView(loader) { q ->
            if (q.pending.isEmpty() && q.details.isEmpty()) Text("Nothing is waiting for your check.", color = Tokens.Muted)
            if (q.pending.isNotEmpty()) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    SectionTitle("To confirm (${q.pending.size})", Modifier.weight(1f))
                    if (q.confirmableCount > 0) AppButton("Confirm all ${q.confirmableCount}", { askAll = q.confirmableCount; askSkipped = q.pending.size - q.confirmableCount }, kind = Kind.Outline, small = true)
                }
            }
            q.pending.forEach { item ->
                val e = item.entry
                Panel {
                    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                            Box(Modifier.size(40.dp).background(Tokens.Soft, RoundedCornerShape(12.dp)), contentAlignment = Alignment.Center) {
                                Text(Format.initial(e.counterparty ?: Format.sourceName(item.srcDomain)), color = Tokens.Muted, fontWeight = FontWeight.SemiBold)
                            }
                            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                                // The amount sits beside the name so the lines below get the full width (a 28-character reference fits).
                                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    Text(e.counterparty ?: Format.sourceName(item.srcDomain) ?: "(no payee)", Modifier.weight(1f), fontWeight = FontWeight.SemiBold, color = Tokens.Text)
                                    Text(Format.signed(e.direction, e.amountMinor), fontWeight = FontWeight.SemiBold, color = if (e.income) Tokens.In else Tokens.Out)
                                }
                                val line = listOfNotNull(Format.shortDay(e.occurredOn, today), item.srcSubject?.takeIf { it != Format.sourceName(item.srcDomain) }).joinToString(" · ")
                                Text(line, fontSize = 14.sp, color = Tokens.Muted)
                                item.txnRef?.let { Text("Ref $it", fontSize = 12.sp, color = Tokens.Muted) }
                                if (!e.note.isNullOrBlank()) Text(e.note, fontSize = 14.sp, color = Tokens.Muted)
                                e.category?.let { Text(Format.capFirst(it), fontSize = 14.sp, color = Tokens.Muted) }
                                e.source?.let { Row { Badge(it, Tokens.AccentSoft, Tokens.Accent) } }
                            }
                        }
                        if (item.similar.isNotEmpty()) {
                            Surface(shape = RoundedCornerShape(12.dp), color = Tokens.WarnSoft) {
                                Column(Modifier.fillMaxWidth().padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                                    Text("Looks similar to an existing entry. Is it the same payment?", color = Tokens.Warn, fontWeight = FontWeight.Medium, fontSize = 14.sp)
                                    item.similar.forEach { s ->
                                        AppButton(
                                            "Same as ${s.occurredOn}" + (s.counterparty?.let { " · $it" } ?: "") + (s.txnRef?.let { " · ref $it" } ?: ""),
                                            { act { vm.call { merge(e.id, s.id) } } }, Modifier.fillMaxWidth(), kind = Kind.Outline, small = true,
                                        )
                                    }
                                }
                            }
                        }
                        // Same indent as the buttons on Home: they line up under the payee, not under the avatar.
                        Row(Modifier.padding(start = 52.dp), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                            AppButton("Confirm", { act { vm.call { confirm(e.id) } } }, Modifier.weight(1f), small = true)
                            AppButton("Edit", { onEdit(e.id) }, kind = Kind.Outline, small = true)
                            AppButton("Reject", { rejecting = item }, kind = Kind.DangerOutline, small = true)
                        }
                    }
                }
            }
            if (q.details.isNotEmpty()) {
                SectionTitle("Needs details")
                Panel {
                    Column {
                        q.details.forEachIndexed { i, d ->
                            if (i > 0) Divider1()
                            Row(Modifier.fillMaxWidth().padding(vertical = 10.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                                Box(Modifier.size(40.dp).background(Tokens.Soft, RoundedCornerShape(12.dp)), contentAlignment = Alignment.Center) {
                                    Text(Format.initial(d.subject ?: d.senderDomain), color = Tokens.Muted, fontWeight = FontWeight.SemiBold)
                                }
                                Column(Modifier.weight(1f)) {
                                    Text(d.subject ?: "(no subject)", fontWeight = FontWeight.SemiBold, color = Tokens.Text)
                                    Text((d.senderDomain ?: "") + " · " + d.receivedAt.take(10), fontSize = 14.sp, color = Tokens.Muted)
                                }
                                AppButton("Complete", { onComplete(d.id) }, kind = Kind.Outline, small = true)
                            }
                        }
                    }
                }
            }
        }
    }

    if (askAll > 0) ConfirmAllDialog(askAll, onYes = { askAll = 0; act { vm.call { confirmAll() } } }, onNo = { askAll = 0 }, skipped = askSkipped)

    rejecting?.let { item ->
        AlertDialog(
            onDismissRequest = { rejecting = null },
            title = { Text("Reject this entry?") },
            text = { Text((item.entry.counterparty ?: Format.sourceName(item.srcDomain) ?: "(no payee)") + " · " + Format.signed(item.entry.direction, item.entry.amountMinor)) },
            confirmButton = { TextButton(onClick = { rejecting = null; act { vm.call { reject(item.entry.id) } } }) { Text("Reject", color = Tokens.Out) } },
            dismissButton = { TextButton(onClick = { rejecting = null }) { Text("Cancel") } },
        )
    }
}
