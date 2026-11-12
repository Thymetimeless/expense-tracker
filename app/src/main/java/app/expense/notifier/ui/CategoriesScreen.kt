package app.expense.notifier.ui

import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.border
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
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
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
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.expense.notifier.api.ApiException
import app.expense.notifier.api.CategoryAdminNode
import app.expense.notifier.api.categoryTree
import app.expense.notifier.api.createCategory
import app.expense.notifier.api.deleteCategory
import app.expense.notifier.api.hideCategory
import app.expense.notifier.api.setCategoryColor
import app.expense.notifier.api.renameCategory
import kotlinx.coroutines.launch

/** The categories of each direction, each with a colour: add, rename, recolour, hide or delete. */
@Composable
fun CategoriesScreen(vm: AppViewModel, onBack: () -> Unit) {
    val loader = rememberLoader(vm, Unit) { categoryTree() }
    val scope = rememberCoroutineScope()
    var problem by remember { mutableStateOf<String?>(null) }
    var openId by remember { mutableStateOf<Long?>(null) }
    var deleting by remember { mutableStateOf<CategoryAdminNode?>(null) }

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
        Modifier.fillMaxSize().statusBarsPadding().imePadding().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        ScreenHeader("Categories", onBack)
        HelpText("Each category has a colour that is used in the charts and lists. Hiding a category keeps old entries as they are and only removes it from the pickers.")
        problem?.let { ErrorBox(it) }
        LoadView(loader) { data ->
            (if (LocalExpenseOnly.current) listOf("expense") else listOf("expense", "income")).forEach { direction ->
                val mine = data.groups.filter { it.direction == direction }
                Panel {
                    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                        SectionTitle(Format.capFirst(direction), Modifier.padding(bottom = 8.dp))
                        mine.forEachIndexed { i, g ->
                            if (i > 0) Box(Modifier.fillMaxWidth().height(1.dp).background(Tokens.Line))
                            CategoryRow(g, data.palette, open = openId == g.id, onToggle = { openId = if (openId == g.id) null else g.id }, ::act, vm) { deleting = it }
                        }
                    }
                }
            }
            AddCategory(data.palette, ::act, vm)
        }
    }

    deleting?.let { c ->
        AlertDialog(
            onDismissRequest = { deleting = null },
            title = { Text("Delete ${Format.capFirst(c.name)}?") },
            text = { Text("This cannot be undone.") },
            confirmButton = { TextButton(onClick = { deleting = null; act { vm.call { deleteCategory(c.id) } } }) { Text("Delete", color = Tokens.Out) } },
            dismissButton = { TextButton(onClick = { deleting = null }) { Text("Cancel") } },
        )
    }
}

@Composable
private fun CategoryRow(
    c: CategoryAdminNode,
    palette: List<String>,
    open: Boolean,
    onToggle: () -> Unit,
    act: (suspend () -> Unit) -> Unit,
    vm: AppViewModel,
    onDelete: (CategoryAdminNode) -> Unit,
) {
    var name by remember(c.id, c.name) { mutableStateOf(c.name) }
    Column(Modifier.fillMaxWidth()) {
        Row(
            Modifier.fillMaxWidth().heightIn(min = 44.dp).clickable(onClick = onToggle).padding(horizontal = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            ColorDot(c.color, 14.dp)
            // Name, a short count (only when there is one) and Edit share one line, so rows stay low.
            Text(Format.capFirst(c.name), Modifier.weight(1f).padding(vertical = 6.dp), fontWeight = FontWeight.SemiBold, color = if (c.hidden) Tokens.Muted else Tokens.Text)
            val meta = listOfNotNull(if (c.count > 0) "${c.count} ${if (c.count == 1) "entry" else "entries"}" else null, if (c.hidden) "hidden" else null).joinToString(" · ")
            if (meta.isNotEmpty()) Text(meta, fontSize = 13.sp, color = Tokens.Muted)
            Text(if (open) "Close" else "Edit", color = Tokens.Accent, fontSize = 14.sp, fontWeight = FontWeight.Medium)
        }
        if (open) {
            Column(Modifier.padding(top = 8.dp, bottom = 8.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                OutlinedTextField(
                    value = name, onValueChange = { name = it }, label = { Text("Name") }, singleLine = true,
                    shape = RoundedCornerShape(12.dp), modifier = Modifier.fillMaxWidth(),
                )
                AppButton("Rename", { act { vm.call { renameCategory(c.id, name) } } }, Modifier.fillMaxWidth(), kind = Kind.Outline, enabled = name.isNotBlank() && name != c.name)
                Text("Colour", fontSize = 14.sp, fontWeight = FontWeight.Medium, color = Tokens.Text)
                ColorChoice(palette, c.color) { picked -> act { vm.call { setCategoryColor(c.id, picked) } } }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    AppButton(if (c.hidden) "Show again" else "Hide", { act { vm.call { hideCategory(c.id, !c.hidden) } } }, Modifier.weight(1f), kind = Kind.Outline)
                    AppButton("Delete", { onDelete(c) }, Modifier.weight(1f), kind = Kind.Danger)
                }
            }
        }
    }
}

/** The palette as round buttons; the chosen one has a ring. */
@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
private fun ColorChoice(palette: List<String>, chosen: String?, onPick: (String) -> Unit) {
    androidx.compose.foundation.layout.FlowRow(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        palette.forEach { hex ->
            val on = hex.equals(chosen, ignoreCase = true)
            Box(
                Modifier.size(44.dp).clickable(role = androidx.compose.ui.semantics.Role.RadioButton, onClickLabel = "Use this colour") { onPick(hex) },
                contentAlignment = Alignment.Center,
            ) {
                Box(Modifier.size(if (on) 36.dp else 30.dp).background(parseColor(hex), androidx.compose.foundation.shape.CircleShape))
                if (on) Box(Modifier.size(42.dp).border(2.dp, Tokens.Text, androidx.compose.foundation.shape.CircleShape))
            }
        }
    }
}

@Composable
private fun AddCategory(palette: List<String>, act: (suspend () -> Unit) -> Unit, vm: AppViewModel) {
    var name by remember { mutableStateOf("") }
    var direction by remember { mutableStateOf("expense") }
    var color by remember { mutableStateOf<String?>(null) }  // null: the server picks the next free colour
    Panel {
        Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
            SectionTitle("Add a category")
            Labeled("Name") { OutlinedTextField(value = name, onValueChange = { name = it }, singleLine = true, shape = RoundedCornerShape(12.dp), modifier = Modifier.fillMaxWidth()) }
            DirectionSwitch(direction) { direction = it }
            Text("Colour (optional)", fontSize = 14.sp, fontWeight = FontWeight.Medium, color = Tokens.Text)
            ColorChoice(palette, color) { color = it }
            AppButton(
                "Add",
                { act { vm.call { createCategory(name, direction, color) }; name = ""; color = null } },
                Modifier.fillMaxWidth(), enabled = name.isNotBlank(),
            )
        }
    }
}
