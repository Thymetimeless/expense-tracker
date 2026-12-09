package app.expense.notifier

import java.net.HttpURLConnection
import java.net.URL

/**
 * How the app talks to the tracker outside the web view: the same signed-in session cookie the web view holds,
 * sent as a Cookie header. There is no token and no stored password. Plain JVM code, so it is unit tested.
 */
class Session(
    baseUrl: String,
    private val cookie: () -> String?,
    private val onSetCookie: (List<String>) -> Unit = {},
    allowInsecure: Boolean = false,
    private val timeoutMs: Int = 15_000,
    // The server's disk can be slow to save; an edit that takes 20 s still lands, so wait for its answer.
    private val readTimeoutMs: Int = 60_000,
) {
    private val base = baseUrl.trim().trimEnd('/')

    init {
        require(base.startsWith("https://") || (allowInsecure && base.startsWith("http://"))) {
            "The server address must start with https://"
        }
    }

    /** A connection to [path] with the session cookie set, or null when nobody is signed in. */
    fun open(path: String): HttpURLConnection? {
        val sessionCookie = cookie() ?: return null
        return openAnonymous(path).also { it.setRequestProperty("Cookie", sessionCookie) }
    }

    /** A connection to [path] without a cookie, for signing in. */
    fun openAnonymous(path: String): HttpURLConnection {
        val connection = URL(base + path).openConnection() as HttpURLConnection
        connection.connectTimeout = timeoutMs
        connection.readTimeout = readTimeoutMs
        connection.instanceFollowRedirects = false
        return connection
    }

    /** The server renews the cookie on every answer, so passing it on keeps a phone that only sends alive. */
    fun remember(connection: HttpURLConnection) {
        connection.headerFields["Set-Cookie"]?.takeIf { it.isNotEmpty() }?.let(onSetCookie)
    }
}
