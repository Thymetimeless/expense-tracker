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
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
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
import app.expense.notifier.api.Similar
import app.expense.notifier.api.confirm
import app.expense.notifier.api.confirmAll
import app.expense.notifier.api.merge
import app.expense.notifier.api.mergeCandidates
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
    var merging by remember { mutableStateOf<Pair<ReviewItem, Similar>?>(null) }
    var picking by remember { mutableStateOf<Pair<ReviewItem, List<Similar>>?>(null) }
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
                                Text(Format.initial(e.counterparty), color = Tokens.Muted, fontWeight = FontWeight.SemiBold)
                            }
                            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                                // The amount sits beside the name so the lines below get the full width (a 28-character reference fits).
                                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    Text(Format.payeeName(e.counterparty, e.cardCheck, e.payment), Modifier.weight(1f), fontWeight = FontWeight.SemiBold, color = Tokens.Text)
                                    Amount(e)
                                }
                                MetaWithPayment(e) {
                                    Text(Format.dayAndTime(e.occurredOn, today, e.time), fontSize = 14.sp, color = Tokens.Muted)
                                    AccountText(e)
                                    e.category?.let {
                                        Row(horizontalArrangement = Arrangement.spacedBy(5.dp), verticalAlignment = Alignment.CenterVertically) {
                                            ColorDot(e.categoryColor, 10.dp)
                                            Text(Format.capFirst(it), fontSize = 14.sp, color = Tokens.Muted)
                                        }
                                    }
                                }
                                EntryNote(e.note)
                                e.cardWaitUntil?.let { Row { Badge("Card or transfer? Decided " + (Format.sourceTime(it) ?: it), Tokens.Soft, Tokens.Muted) } }
                            }
                        }
                        if (item.similar.isNotEmpty()) {
                            Surface(shape = RoundedCornerShape(12.dp), color = Tokens.WarnSoft) {
                                Column(Modifier.fillMaxWidth().padding(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                                    Text("Might be the same payment as:", color = Tokens.Warn, fontWeight = FontWeight.Medium, fontSize = 14.sp)
                                    // This entry's own time and sources, so the candidates below can be compared with it.
                                    Text(
                                        "This one: " + Format.dayAndTime(e.occurredOn, today, item.time) +
                                            (if (item.sources.isNotEmpty()) " · From: " + item.sources.joinToString(", ") else ""),
                                        fontSize = 14.sp, color = Tokens.Warn,
                                    )
                                    item.similar.forEach { s ->
                                        Surface(shape = RoundedCornerShape(10.dp), color = Tokens.Card) {
                                            Column(Modifier.fillMaxWidth().padding(10.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                                                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                                    Text(Format.payeeName(s.counterparty, s.cardCheck), Modifier.weight(1f), fontWeight = FontWeight.SemiBold, color = Tokens.Text)
                                                    Text(Format.signed(s.direction, s.amountMinor), fontWeight = FontWeight.SemiBold, color = if (s.direction == "income") Tokens.In else Tokens.Out)
                                                }
                                                Text(
                                                    Format.dayAndTime(s.occurredOn, today, s.time) + " · " + if (s.confirmed) "confirmed" else "waiting for review",
                                                    fontSize = 14.sp, color = Tokens.Muted,
                                                )
                                                if (s.sources.isNotEmpty()) Text("From: " + s.sources.joinToString(", "), fontSize = 14.sp, color = Tokens.Muted)
                                                Row(Modifier.padding(top = 6.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                                    AppButton("View", { onEdit(s.id) }, Modifier.weight(1f), kind = Kind.Outline, small = true)
                                                    AppButton("Same payment", { merging = item to s }, Modifier.weight(1f), kind = Kind.Outline, small = true)
                                                }
                                            }
                                        }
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
                        // Any amount: a shop can charge one discounted total for several receipt mails.
                        Row(Modifier.padding(start = 52.dp)) {
                            AppButton("Same payment as…", {
                                scope.launch {
                                    problem = null
                                    try { picking = item to vm.call { mergeCandidates(e.id) } } catch (x: ApiException) { problem = x.message }
                                }
                            }, kind = Kind.Ghost, small = true)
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

    merging?.let { (item, other) ->
        val mine = Format.payeeName(item.entry.counterparty, item.entry.cardCheck, item.entry.payment)
        AlertDialog(
            onDismissRequest = { merging = null },
            title = { Text("Same payment?") },
            text = {
                Text(
                    "\"$mine\" ${Format.signed(item.entry.direction, item.entry.amountMinor)} will be removed from Review. " +
                        "The other entry, \"${Format.payeeName(other.counterparty, other.cardCheck)}\" ${Format.signed(other.direction, other.amountMinor)}, " +
                        "keeps its details and also counts this source.",
                )
            },
            confirmButton = { Button(onClick = { merging = null; act { vm.call { merge(item.entry.id, other.id) } } }) { Text("Yes, same payment") } },
            dismissButton = { TextButton(onClick = { merging = null }) { Text("Cancel") } },
        )
    }

    picking?.let { (item, candidates) ->
        AlertDialog(
            onDismissRequest = { picking = null },
            title = { Text("Same payment as…") },
            text = {
                Column(Modifier.heightIn(max = 420.dp).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    if (candidates.isEmpty()) Text("No other entries within 2 days.", color = Tokens.Muted)
                    candidates.forEach { s ->
                        Surface(shape = RoundedCornerShape(10.dp), color = Tokens.Soft, modifier = Modifier.fillMaxWidth().clickable { picking = null; merging = item to s }) {
                            Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    Text(Format.payeeName(s.counterparty, s.cardCheck), Modifier.weight(1f), fontWeight = FontWeight.SemiBold, color = Tokens.Text)
                                    Text(Format.signed(s.direction, s.amountMinor), fontWeight = FontWeight.SemiBold, color = if (s.direction == "income") Tokens.In else Tokens.Out)
                                }
                                Text(
                                    Format.dayAndTime(s.occurredOn, today, s.time) + " · " + (if (s.confirmed) "confirmed" else "waiting for review") +
                                        (if (s.sources.isNotEmpty()) " · From: " + s.sources.joinToString(", ") else ""),
                                    fontSize = 14.sp, color = Tokens.Muted,
                                )
                            }
                        }
                    }
                }
            },
            confirmButton = {},
            dismissButton = { TextButton(onClick = { picking = null }) { Text("Cancel") } },
        )
    }

    rejecting?.let { item ->
        AlertDialog(
            onDismissRequest = { rejecting = null },
            title = { Text("Reject this entry?") },
            text = { Text(Format.payeeName(item.entry.counterparty, item.entry.cardCheck, item.entry.payment) + " · " + Format.signed(item.entry.direction, item.entry.amountMinor)) },
            confirmButton = { TextButton(onClick = { rejecting = null; act { vm.call { reject(item.entry.id) } } }) { Text("Reject", color = Tokens.Out) } },
            dismissButton = { TextButton(onClick = { rejecting = null }) { Text("Cancel") } },
        )
    }
}
