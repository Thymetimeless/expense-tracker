package app.expense.notifier.ui

import android.widget.Toast
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.expense.notifier.Prefs
import app.expense.notifier.api.ApiException
import app.expense.notifier.api.StatusCheck
import app.expense.notifier.api.healthz
import app.expense.notifier.api.statusReport
import app.expense.notifier.api.testReader
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

private fun levelColor(level: String) = when (level) {
    "ok" -> Tokens.In
    "warn" -> Tokens.Warn
    "fail" -> Tokens.Out
    else -> Tokens.Muted
}

/**
 * Is everything working? The app checks what only it can see (can it reach the server, did the server restart,
 * is it still signed in) and then shows the server's own checks. Calls the API directly rather than through
 * the view model, so a lost sign-in is shown here instead of throwing the user to the login screen.
 */
@Composable
fun StatusScreen(vm: AppViewModel, onBack: () -> Unit) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var tick by remember { mutableIntStateOf(0) }
    var rows by remember { mutableStateOf<List<StatusCheck>?>(null) }
    var testing by remember { mutableStateOf(false) }

    LaunchedEffect(tick) {
        rows = null
        rows = withContext(Dispatchers.IO) { collect(vm, Prefs(context)) }
    }

    Column(
        Modifier.fillMaxSize().statusBarsPadding().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        ScreenHeader("Status", onBack)
        val list = rows
        if (list == null) {
            DelayedSpinner()
        } else {
            val worst = if (list.any { it.level == "fail" }) "fail" else if (list.any { it.level == "warn" }) "warn" else "ok"
            val problems = list.count { it.level == "fail" || it.level == "warn" }
            when (worst) {
                "ok" -> Banner("Everything works.")
                "fail" -> ErrorBox("Something is not working. $problems to check.")
                else -> Banner("Something needs a look. $problems to check.")
            }
            Panel {
                Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    list.forEach { c ->
                        Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.Top) {
                            Box(Modifier.padding(top = 6.dp).size(12.dp).background(levelColor(c.level), CircleShape))
                            Column(Modifier.weight(1f)) {
                                Text(c.name, fontWeight = FontWeight.SemiBold, color = Tokens.Text)
                                Text(c.detail, fontSize = 14.sp, color = Tokens.Muted)
                            }
                            Text(
                                when (c.level) { "ok" -> "OK"; "warn" -> "Late"; "fail" -> "Down"; else -> "" },
                                fontWeight = FontWeight.Medium, color = levelColor(c.level),
                            )
                        }
                    }
                }
            }
            AppButton("Check again", { tick++ }, Modifier.fillMaxWidth(), kind = Kind.Outline)
            // An account the reader is not enabled for has nothing to test.
            if (list.none { it.name == "Reader (agy)" && it.level == "info" }) {
            AppButton(
                if (testing) "Testing the reader (about 15 seconds)..." else "Test the reader now",
                {
                    testing = true
                    scope.launch {
                        val message = try {
                            withContext(Dispatchers.IO) { vm.api.testReader() }
                        } catch (e: ApiException) {
                            e.message.orEmpty()
                        }
                        testing = false
                        Toast.makeText(context, "Reader test: $message", Toast.LENGTH_LONG).show()
                        tick++
                    }
                },
                Modifier.fillMaxWidth(), enabled = !testing && list.none { it.name == "Connection" && it.level == "fail" },
            )
            Text("The reader test sends one made-up receipt to Google through agy.", fontSize = 13.sp, color = Tokens.Muted)
            }
        }
    }
}

/** The app's own checks first, then the server's. Runs on a background thread. */
private fun collect(vm: AppViewModel, prefs: Prefs): List<StatusCheck> {
    val out = ArrayList<StatusCheck>()
    val started = try {
        vm.api.healthz()
    } catch (e: ApiException) {
        return listOf(StatusCheck("Connection", "fail", e.message.orEmpty()))
    }
    out += StatusCheck("Connection", "ok", "The server answers")
    val before = prefs.lastServerStart
    when {
        started == null -> {}
        before == null -> out += StatusCheck("Server start", "ok", "Running since ${Format.sourceTime(started)}")
        before != started -> out += StatusCheck("Server start", "warn", "The server restarted at ${Format.sourceTime(started)}, since you last looked")
        else -> out += StatusCheck("Server start", "ok", "Running since ${Format.sourceTime(started)}, no restart")
    }
    if (started != null) prefs.lastServerStart = started

    try {
        out += StatusCheck("Sign-in", "ok", "Signed in as ${vm.api.me().username}")
    } catch (e: ApiException) {
        out += if (e.signedOut) StatusCheck("Sign-in", "fail", "Signed out. Log in again from the login screen.")
        else StatusCheck("Sign-in", "fail", e.message.orEmpty())
        return out
    }
    try {
        out += vm.api.statusReport().checks.filter { it.name != "Server" }  // the "Server start" row above says the same
    } catch (e: ApiException) {
        out += StatusCheck("Server checks", "fail", e.message.orEmpty())
    }
    return out
}
