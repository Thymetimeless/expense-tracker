package app.expense.notifier

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import app.expense.notifier.ui.AppShell
import app.expense.notifier.ui.AppViewModel
import app.expense.notifier.ui.AuthState
import app.expense.notifier.ui.ExpenseTheme
import app.expense.notifier.ui.LoginScreen
import app.expense.notifier.ui.Tokens

/** The app: native screens for everything the tracker does. */
class MainActivity : ComponentActivity() {
    private val vm: AppViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // The screens are light in every system theme, so the bars must be light too (dark icons, no grey scrim).
        val light = SystemBarStyle.light(android.graphics.Color.TRANSPARENT, android.graphics.Color.TRANSPARENT)
        enableEdgeToEdge(statusBarStyle = light, navigationBarStyle = light)
        Startup.onCreate(this)
        if (savedInstanceState == null) vm.openRoute = opened(intent)
        setContent { ExpenseTheme { Root(vm) } }
    }

    override fun onNewIntent(intent: android.content.Intent) {
        super.onNewIntent(intent)
        opened(intent)?.let { vm.openRoute = it }
    }

    /** The screen a widget button asked for: only Review, Add, the widget settings and one day can be opened this way. */
    private fun opened(intent: android.content.Intent?): String? =
        intent?.getStringExtra(OPEN)?.takeIf {
            it == app.expense.notifier.ui.Routes.REVIEW || it == app.expense.notifier.ui.Routes.ADD || it == "widget" || DAY_ROUTE.matches(it)
        }

    companion object {
        /** Intent extra naming the screen to open (set by the home-screen widget). */
        const val OPEN = "open"

        /** A day from the widget: its entries (day/) or its categories (daybar/). */
        private val DAY_ROUTE = Regex("""(day|daybar)/\d{4}-\d{2}-\d{2}""")
    }

    override fun onResume() {
        super.onResume()
        Startup.onResume(this)
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        Startup.onPermissionResult(this, requestCode)
    }
}

@Composable
private fun Root(vm: AppViewModel) {
    when (val state = vm.auth) {
        AuthState.Checking -> Box(Modifier.fillMaxSize().background(Tokens.Bg), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
        AuthState.SignedOut -> LoginScreen(vm.loginError, vm.busy, vm::signIn)
        is AuthState.SignedIn -> androidx.compose.runtime.CompositionLocalProvider(app.expense.notifier.ui.LocalExpenseOnly provides vm.expenseOnly) { AppShell(vm, state.username) }
        is AuthState.Problem -> Column(
            Modifier.fillMaxSize().background(Tokens.Bg).safeDrawingPadding().padding(24.dp),
            verticalArrangement = Arrangement.Center,
        ) {
            Text(state.message, color = Tokens.Text, modifier = Modifier.padding(bottom = 16.dp))
            Button(onClick = vm::check) { Text("Try again") }
        }
    }
}
