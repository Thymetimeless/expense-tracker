package app.expense.notifier

import java.io.IOException
import java.net.HttpURLConnection

/** What to do with a queued notification after one attempt to send it. */
sealed interface SendResult {
    /** The server took it (or deliberately ignored it): remove it from the queue. */
    data class Sent(val status: Int) : SendResult

    /** A temporary problem (offline, server busy): keep it and try again later. */
    data class Retry(val reason: String) : SendResult

    /** Not signed in, or the session was refused: keep everything and ask the user to sign in. */
    data class AuthFailed(val status: Int) : SendResult

    /** The server will never accept this one (bad payload): drop it. */
    data class Rejected(val status: Int, val reason: String) : SendResult
}

class Sender(private val session: Session) {
    fun post(json: String): SendResult {
        val connection: HttpURLConnection? = try {
            session.open(PATH)
        } catch (e: IOException) {
            return SendResult.Retry(e.message ?: "bad address")
        }
        if (connection == null) return SendResult.AuthFailed(401)  // nobody is signed in
        return try {
            connection.requestMethod = "POST"
            connection.doOutput = true
            connection.setRequestProperty("Content-Type", "application/json; charset=utf-8")
            connection.outputStream.use { it.write(json.toByteArray(Charsets.UTF_8)) }
            val result = classify(connection.responseCode)
            if (result is SendResult.Sent) session.remember(connection)
            result
        } catch (e: IOException) {
            SendResult.Retry(e.message ?: "network error")
        } finally {
            connection.disconnect()
        }
    }

    companion object {
        const val PATH = "/api/notifications"

        fun classify(code: Int): SendResult = when {
            code in 200..299 -> SendResult.Sent(code)
            code == 401 || code == 403 -> SendResult.AuthFailed(code)
            code == 408 || code == 429 || code >= 500 -> SendResult.Retry("server answered $code")
            code in 300..399 -> SendResult.Retry("server redirected ($code): check the address")
            else -> SendResult.Rejected(code, "server refused it ($code)")
        }
    }
}
