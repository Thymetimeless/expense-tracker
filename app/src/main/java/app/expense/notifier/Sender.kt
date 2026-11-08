package app.expense.notifier

import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

/** What to do with a queued notification after one attempt to send it. */
sealed interface SendResult {
    /** The server took it (or deliberately ignored it): remove it from the queue. */
    data class Sent(val status: Int) : SendResult

    /** A temporary problem (offline, server busy): keep it and try again later. */
    data class Retry(val reason: String) : SendResult

    /** The token is wrong or revoked: keep everything and tell the user. */
    data class AuthFailed(val status: Int) : SendResult

    /** The server will never accept this one (bad payload): drop it. */
    data class Rejected(val status: Int, val reason: String) : SendResult
}

class Sender(
    baseUrl: String,
    private val token: String,
    private val allowInsecure: Boolean = false,
    private val timeoutMs: Int = 15_000,
) {
    private val endpoint: String = baseUrl.trim().trimEnd('/') + PATH

    init {
        require(endpoint.startsWith("https://") || (allowInsecure && endpoint.startsWith("http://"))) {
            "The server address must start with https://"
        }
    }

    fun post(json: String): SendResult {
        val connection = try {
            URL(endpoint).openConnection() as HttpURLConnection
        } catch (e: IOException) {
            return SendResult.Retry(e.message ?: "bad address")
        }
        return try {
            connection.requestMethod = "POST"
            connection.connectTimeout = timeoutMs
            connection.readTimeout = timeoutMs
            connection.doOutput = true
            connection.instanceFollowRedirects = false
            connection.setRequestProperty("Authorization", "Bearer $token")
            connection.setRequestProperty("Content-Type", "application/json; charset=utf-8")
            connection.outputStream.use { it.write(json.toByteArray(Charsets.UTF_8)) }
            classify(connection.responseCode)
        } catch (e: IOException) {
            SendResult.Retry(e.message ?: "network error")
        } finally {
            connection.disconnect()
        }
    }

    /** A harmless request that proves the address and token work: the server answers "ignored" for it. */
    fun test(): SendResult = post(Payload.build(TEST_PACKAGE, "Connection test", "Test from the phone", System.currentTimeMillis(), null))

    companion object {
        const val PATH = "/api/notifications"
        const val TEST_PACKAGE = "app.expense.notifier"

        fun classify(code: Int): SendResult = when {
            code in 200..299 -> SendResult.Sent(code)
            code == 401 || code == 403 -> SendResult.AuthFailed(code)
            code == 408 || code == 429 || code >= 500 -> SendResult.Retry("server answered $code")
            code in 300..399 -> SendResult.Retry("server redirected ($code): check the address")
            else -> SendResult.Rejected(code, "server refused it ($code)")
        }
    }
}
