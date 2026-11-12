package app.expense.notifier.api

import app.expense.notifier.Multipart
import app.expense.notifier.Session
import org.json.JSONObject
import java.io.IOException
import java.util.UUID

/** The server said no (or could not be reached). [status] is the HTTP status, 0 when there was no answer. */
class ApiException(val status: Int, message: String) : Exception(message) {
    val signedOut: Boolean get() = status == 401
}

/**
 * The native screens' view of the tracker: JSON over the same session cookie as the web pages (see the tracker's
 * `app/api.py`). Calls block, so run them off the main thread. Plain JVM code apart from [Session]'s cookie store,
 * so it is unit tested against a tiny local server.
 */
class ApiClient(private val session: Session) {
    @Volatile private var csrf: String? = null

    /** Signs in. The session cookie goes to the store behind [Session]; returns the user name. */
    fun login(username: String, password: String): String {
        val reply = exchange(session.openAnonymous("/api/login"), "POST", JSONObject().put("username", username).put("password", password))
        csrf = reply.getString("csrf")
        return reply.getString("username")
    }

    /** Who is signed in, or an [ApiException] with [ApiException.signedOut] when nobody is. */
    fun me(): Me {
        val reply = get("/api/me")
        csrf = reply.getString("csrf")
        return Me(reply.getString("username"), reply.getInt("pending_count"), reply.optString("mode", "both"))
    }

    /** Switches this account between "both" (income and expenses) and "expense" (income is kept but hidden). */
    fun setMode(mode: String) {
        post("/api/mode", JSONObject().put("mode", mode))
    }

    fun logout() {
        try {
            post("/api/logout")
        } catch (e: ApiException) {
            // already signed out on the server: nothing left to do
        }
        csrf = null
    }

    // ---- plumbing, used by the screens' calls added next to this ---------------------------------

    internal fun get(path: String): JSONObject = call("GET", path, null)

    internal fun post(path: String, body: JSONObject? = null): JSONObject = call("POST", path, body ?: JSONObject())

    internal fun put(path: String, body: JSONObject): JSONObject = call("PUT", path, body)

    internal fun delete(path: String): JSONObject = call("DELETE", path, null)

    /** Sends a file as multipart/form-data (the tracker reads it and answers after that, so the wait is long). */
    internal fun upload(path: String, fields: Map<String, String>, filename: String, contentType: String, data: ByteArray): JSONObject {
        for (attempt in 0..1) {
            val connection = session.open(path) ?: throw ApiException(401, "Not signed in.")
            connection.setRequestProperty("X-CSRF", csrf ?: fetchToken())
            val boundary = "----expense" + UUID.randomUUID().toString().replace("-", "")
            val body = Multipart.build(boundary, fields, "file", filename, contentType, data)
            connection.readTimeout = maxOf(connection.readTimeout, 120_000)
            connection.setRequestProperty("Content-Type", "multipart/form-data; boundary=$boundary")
            connection.setFixedLengthStreamingMode(body.size)
            try {
                return exchangeRaw(connection, "POST", body)
            } catch (e: ApiException) {
                if (e.status == 403 && attempt == 0) {
                    csrf = null
                    continue
                }
                throw e
            }
        }
        throw ApiException(403, "The server refused the request.")
    }

    /** A binary answer such as a receipt photo. */
    internal fun getBytes(path: String): ByteArray {
        val connection = session.open(path) ?: throw ApiException(401, "Not signed in.")
        try {
            connection.requestMethod = "GET"
            val status = connection.responseCode
            if (status !in 200..299) {
                val text = connection.errorStream?.bufferedReader(Charsets.UTF_8)?.use { it.readText() }.orEmpty()
                throw ApiException(status, detail(status, text))
            }
            session.remember(connection)
            return connection.inputStream.use { it.readBytes() }
        } catch (e: IOException) {
            throw ApiException(0, "Could not reach the server (${e.message ?: "no answer"}). Is Tailscale on?")
        } finally {
            connection.disconnect()
        }
    }

    private fun call(method: String, path: String, body: JSONObject?): JSONObject {
        val writes = method != "GET"
        // A changed request needs the token from /api/me. When the server forgot ours (new session), fetch it once and retry.
        for (attempt in 0..1) {
            val connection = session.open(path) ?: throw ApiException(401, "Not signed in.")
            if (writes) {
                val token = csrf ?: fetchToken()
                connection.setRequestProperty("X-CSRF", token)
            }
            try {
                return exchange(connection, method, body)
            } catch (e: ApiException) {
                if (e.status == 403 && writes && attempt == 0) {
                    csrf = null
                    continue
                }
                throw e
            }
        }
        throw ApiException(403, "The server refused the request.")
    }

    private fun fetchToken(): String {
        me()
        return csrf ?: throw ApiException(403, "No token from the server.")
    }

    private fun exchange(connection: java.net.HttpURLConnection, method: String, body: JSONObject?): JSONObject {
        if (body != null) connection.setRequestProperty("Content-Type", "application/json; charset=utf-8")
        return exchangeRaw(connection, method, body?.toString()?.toByteArray(Charsets.UTF_8))
    }

    private fun exchangeRaw(connection: java.net.HttpURLConnection, method: String, body: ByteArray?): JSONObject {
        try {
            connection.requestMethod = method
            connection.setRequestProperty("Accept", "application/json")
            if (body != null) {
                connection.doOutput = true
                connection.outputStream.use { it.write(body) }
            }
            val status = connection.responseCode
            val text = (if (status in 200..299) connection.inputStream else connection.errorStream)
                ?.bufferedReader(Charsets.UTF_8)?.use { it.readText() }.orEmpty()
            session.remember(connection)  // the server renews the cookie on every answer
            if (status !in 200..299) throw ApiException(status, detail(status, text))
            return if (text.isBlank()) JSONObject() else JSONObject(text)
        } catch (e: IOException) {
            throw ApiException(0, "Could not reach the server (${e.message ?: "no answer"}). Is Tailscale on?")
        } finally {
            connection.disconnect()
        }
    }

    /** The server's `{"detail": "..."}` message; a validation error list or an unreadable body gets a plain sentence. */
    private fun detail(status: Int, text: String): String = try {
        JSONObject(text).opt("detail").let { if (it is String) it else "The server did not accept that (HTTP $status)." }
    } catch (e: Exception) {
        // 502 to 504 come from the proxy in front of the tracker, when the tracker itself is not running.
        if (status in 502..504) "The tracker is not answering (HTTP $status). Is the server running?" else "The server answered HTTP $status."
    }
}

data class Me(val username: String, val pendingCount: Int, val mode: String = "both")
