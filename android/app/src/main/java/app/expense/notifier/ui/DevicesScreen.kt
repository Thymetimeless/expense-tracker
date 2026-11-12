package app.expense.notifier.ui

import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.clickable
import android.content.Context
import android.content.Intent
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
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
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
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.expense.notifier.Gallery
import app.expense.notifier.MaintenanceWorker
import app.expense.notifier.PhotoFilter
import app.expense.notifier.PhotoWorker
import app.expense.notifier.Prefs
import app.expense.notifier.api.ApiException
import app.expense.notifier.api.addAlbum
import app.expense.notifier.api.addApp
import app.expense.notifier.api.devices
import app.expense.notifier.api.removeAlbum
import app.expense.notifier.api.removeApp
import kotlinx.coroutines.launch

/** The apps whose notifications this phone sends, and the photo albums it watches for payment slips. */
@Composable
fun DevicesScreen(vm: AppViewModel, onBack: () -> Unit) {
    val loader = rememberLoader(vm, Unit) { devices() }
    val scope = rememberCoroutineScope()
    val context = LocalContext.current
    var problem by remember { mutableStateOf<String?>(null) }

    fun act(block: suspend () -> Unit) = scope.launch {
        problem = null
        try {
            block()
            vm.changed()
            MaintenanceWorker.enqueueNow(context)  // the phone fetches the new lists right away
        } catch (e: ApiException) {
            problem = e.message
        }
    }

    Column(
        Modifier.fillMaxSize().statusBarsPadding().imePadding().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        ScreenHeader("Phone sync", onBack)
        HelpText(
            "This app sends notifications from the apps you allow here to the tracker. Each one is read, checked against your existing entries, and waits in Review. " +
                "One-time codes are dropped on the server and card numbers are removed before anything is read. Notifications from other apps never leave the phone.",
        )
        problem?.let { ErrorBox(it) }
        LoadView(loader) { d ->
            d.disabled?.let { Banner("$it Notifications will be refused until that is fixed.") }

            SectionTitle("Allowed apps")
            if (d.apps.isEmpty()) Text("No apps yet, so every notification stays on the phone.", color = Tokens.Muted, fontSize = 14.sp)
            d.apps.forEach { a ->
                Panel {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(a.label ?: a.packageName, fontWeight = FontWeight.SemiBold, color = Tokens.Text)
                            if (a.label != null) Text(a.packageName, fontSize = 13.sp, color = Tokens.Muted)
                        }
                        AppButton("Remove", { act { vm.call { removeApp(a.packageName) } } }, kind = Kind.Ghost, small = true)
                    }
                }
            }
            AddApp(context) { pkg, label -> act { vm.call { addApp(pkg, label) } } }

            SectionTitle("Photo albums", Modifier.padding(top = 8.dp))
            HelpText(
                "This app looks at new photos in the albums you allow here, such as Screenshots. A photo that looks like a slip is sent to the tracker, where Gemini reads it and decides " +
                    "whether it is a payment slip or receipt. If it is, it waits in Review. Photos in other albums never leave the phone, and the tracker does not keep the photos. " +
                    "Slip images show names and account numbers, and they are read by Google.",
            )
            if (d.albums.isEmpty()) Text("No albums yet, so no photo leaves the phone.", color = Tokens.Muted, fontSize = 14.sp)
            d.albums.forEach { a ->
                Panel {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(a, Modifier.weight(1f), fontWeight = FontWeight.SemiBold, color = Tokens.Text)
                        AppButton("Remove", { act { vm.call { removeAlbum(a) } } }, kind = Kind.Ghost, small = true)
                    }
                }
            }
            AddAlbum(context) { album -> act { vm.call { addAlbum(album) } } }
            if (d.albums.isNotEmpty()) {
                // A scan normally continues from the last one; this starts again from the 1st of this month (up to 200 photos).
                AppButton(
                    "Read photos since the 1st of this month",
                    {
                        val prefs = Prefs(context)
                        prefs.lastPhotoScan = PhotoFilter.monthStartSec(System.currentTimeMillis() / 1000)
                        prefs.photoBackfill = true
                        PhotoWorker.scanNow(context)
                        android.widget.Toast.makeText(context, "Reading photos since the 1st of this month. Slips will appear in Review.", android.widget.Toast.LENGTH_LONG).show()
                    },
                    Modifier.fillMaxWidth(), kind = Kind.Outline,
                )
            }
        }
    }
}

/** The phone's launcher apps (name, package), without this app. Needs no permission thanks to the manifest's `queries`. */
fun installedApps(context: Context): List<Pair<String, String>> {
    val pm = context.packageManager
    val launcher = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
    return pm.queryIntentActivities(launcher, 0)
        .map { it.loadLabel(pm).toString() to it.activityInfo.packageName }
        .filter { it.second != context.packageName }
        .distinctBy { it.second }
        .sortedBy { it.first.lowercase() }
}

@Composable
private fun AddApp(context: Context, onAdd: (String, String) -> Unit) {
    var pkg by remember { mutableStateOf("") }
    var label by remember { mutableStateOf("") }
    val apps = remember { installedApps(context) }
    var manual by remember { mutableStateOf(false) }
    Panel {
        Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
            SearchableSelect("Pick from this phone's apps", label.ifBlank { "Choose an app" }, apps.map { (name, p) -> (name to p) to "$name ($p)" }) { (name, p) ->
                pkg = p
                label = name
            }
            // The package name is a technical detail: it is only shown to someone who needs to type one.
            if (manual) {
                Labeled("Package name") {
                    OutlinedTextField(
                        value = pkg, onValueChange = { pkg = it }, placeholder = { Text("com.example.bank") }, singleLine = true,
                        shape = RoundedCornerShape(12.dp), modifier = Modifier.fillMaxWidth(),
                        keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.None, autoCorrectEnabled = false),
                    )
                }
                Labeled("Label (optional)") {
                    OutlinedTextField(
                        value = label, onValueChange = { label = it }, placeholder = { Text("for example: My bank") }, singleLine = true,
                        shape = RoundedCornerShape(12.dp), modifier = Modifier.fillMaxWidth(),
                    )
                }
            }
            Text(
                if (manual) "Hide the package name" else "An app is not in the list? Type its package name",
                fontSize = 14.sp, fontWeight = FontWeight.Medium, color = Tokens.Accent,
                modifier = Modifier.heightIn(min = 44.dp).clickable { manual = !manual }.padding(vertical = 10.dp),
            )
            AppButton("Allow this app", { onAdd(pkg, label); pkg = ""; label = "" }, Modifier.fillMaxWidth(), enabled = pkg.isNotBlank())
        }
    }
}

@Composable
private fun AddAlbum(context: Context, onAdd: (String) -> Unit) {
    var album by remember { mutableStateOf("") }
    val albums = remember { Gallery.albums(context) }
    Panel {
        Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
            if (albums.isNotEmpty()) {
                SelectField("Pick from this phone's albums", "Choose an album", albums.map { (name, count) -> name to "$name ($count)" }) { album = it }
            } else {
                Text("Allow access to pictures when Android asks to pick an album from the list. You can also type the name.", fontSize = 14.sp, color = Tokens.Muted)
            }
            Labeled("Album name") {
                OutlinedTextField(
                    value = album, onValueChange = { album = it }, placeholder = { Text("Screenshots") }, singleLine = true,
                    shape = RoundedCornerShape(12.dp), modifier = Modifier.fillMaxWidth(),
                )
            }
            AppButton("Watch this album", { onAdd(album); album = "" }, Modifier.fillMaxWidth(), enabled = album.isNotBlank())
        }
    }
}
