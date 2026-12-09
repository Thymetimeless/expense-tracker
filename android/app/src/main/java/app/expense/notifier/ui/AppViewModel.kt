package app.expense.notifier.ui

import android.app.Application
import android.widget.Toast
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import app.expense.notifier.Auth
import app.expense.notifier.MaintenanceWorker
import app.expense.notifier.Prefs
import app.expense.notifier.SendWorker
import app.expense.notifier.widget.WidgetWorker
import app.expense.notifier.api.ApiClient
import app.expense.notifier.api.ApiException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

sealed interface AuthState {
    data object Checking : AuthState
    data object SignedOut : AuthState
    data class SignedIn(val username: String) : AuthState
    data class Problem(val message: String) : AuthState
}

/** Who is signed in, and the one [ApiClient] every screen shares. Screens call the server through [call]. */
class AppViewModel(app: Application) : AndroidViewModel(app) {
    val api = ApiClient(Auth.session())

    var auth: AuthState by mutableStateOf(AuthState.Checking)
        private set
    var pendingCount by mutableIntStateOf(0)
    /** A screen the home-screen widget asked to open (Review or Add); AppShell goes there once signed in. */
    var openRoute: String? by mutableStateOf(null)
    /** True when the account tracks expenses only: every screen then leaves income out. */
    var expenseOnly by mutableStateOf(false)
        private set
    /** Goes up whenever something was changed, so open screens load again. */
    var dataVersion by mutableIntStateOf(0)
        private set
    var loginError: String? by mutableStateOf(null)
        private set
    var busy by mutableStateOf(false)
        private set

    init {
        check()
    }

    /** Asks the server who we are. Without a stored cookie there is nothing to ask. */
    fun check() {
        if (Auth.cookie() == null) {
            auth = AuthState.SignedOut
            return
        }
        auth = AuthState.Checking
        viewModelScope.launch {
            auth = try {
                val me = withContext(Dispatchers.IO) { api.me() }
                pendingCount = me.pendingCount
                expenseOnly = me.mode == "expense"
                signedIn(me.username)
            } catch (e: ApiException) {
                if (e.signedOut) AuthState.SignedOut else AuthState.Problem(e.message.orEmpty())
            }
        }
    }

    fun signIn(username: String, password: String) {
        if (busy) return
        busy = true
        loginError = null
        viewModelScope.launch {
            try {
                val name = withContext(Dispatchers.IO) { api.login(username.trim(), password) }
                val me = withContext(Dispatchers.IO) { api.me() }
                pendingCount = me.pendingCount
                expenseOnly = me.mode == "expense"
                auth = signedIn(name)
            } catch (e: ApiException) {
                loginError = e.message
            } finally {
                busy = false
            }
        }
    }

    fun signOut() {
        viewModelScope.launch {
            withContext(Dispatchers.IO) { api.logout() }
            Auth.clear()
            auth = AuthState.SignedOut
        }
    }

    /**
     * Runs [block] on the server connection off the main thread. When the server says we are signed out, the app
     * goes back to the login screen; the exception still reaches the caller so it can stop what it was doing.
     */
    suspend fun <T> call(block: ApiClient.() -> T): T = try {
        withContext(Dispatchers.IO) { api.block() }
    } catch (e: ApiException) {
        if (e.signedOut) auth = AuthState.SignedOut
        throw e
    }

    /**
     * Saves in the background so the screen can close at once: [block] runs after the caller has gone, then open
     * screens reload. A failure is shown as a toast, since the form that made it is gone.
     */
    fun saveInBackground(block: ApiClient.() -> String?) {
        viewModelScope.launch {
            try {
                call(block)?.let { Toast.makeText(getApplication(), it, Toast.LENGTH_LONG).show() }
            } catch (e: ApiException) {
                Toast.makeText(getApplication(), "Not saved: " + e.message, Toast.LENGTH_LONG).show()
            }
            changed()
        }
    }

    /** Call after any change (add, edit, confirm...): open screens reload and the Review badge is refreshed. */
    fun changed() {
        dataVersion++
        WidgetWorker.refreshNow(getApplication())
        viewModelScope.launch {
            try {
                val me = withContext(Dispatchers.IO) { api.me() }
                pendingCount = me.pendingCount
                expenseOnly = me.mode == "expense"
            } catch (e: ApiException) {
                if (e.signedOut) auth = AuthState.SignedOut
            }
        }
    }

    /** Switches the tracking mode on the server, then reloads every open screen. */
    fun switchTracking(on: Boolean) {
        viewModelScope.launch {
            try {
                withContext(Dispatchers.IO) { api.setMode(if (on) "expense" else "both") }
                expenseOnly = on
                changed()
            } catch (e: ApiException) {
                if (e.signedOut) auth = AuthState.SignedOut
            }
        }
    }

    private fun signedIn(username: String): AuthState {
        // Work queued while signed out (notifications, photos) can go now, and the "sign in again" prompt is stale.
        val app = getApplication<Application>()
        Prefs(app).authFailed = false
        MaintenanceWorker.enqueueNow(app)
        SendWorker.enqueue(app)
        WidgetWorker.refreshNow(app)
        return AuthState.SignedIn(username)
    }
}
