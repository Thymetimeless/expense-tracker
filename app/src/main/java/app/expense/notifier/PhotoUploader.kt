package app.expense.notifier

import java.io.IOException
import java.net.HttpURLConnection
import java.util.UUID

/** Posts one already shrunk picture to the tracker. Plain JVM code (no Android classes), so it is unit tested. */
class PhotoUploader(private val session: Session) {
    fun post(jpeg: ByteArray, album: String, takenAtMs: Long): SendResult {
        val connection: HttpURLConnection? = try {
            session.open(PATH)
        } catch (e: IOException) {
            return SendResult.Retry(e.message ?: "bad address")
        }
        if (connection == null) return SendResult.AuthFailed(401)  // nobody is signed in
        val boundary = "----expense" + UUID.randomUUID().toString().replace("-", "")
        val body = Multipart.build(
            boundary,
            mapOf("album" to album, "taken_at" to takenAtMs.toString()),
            "file", "slip.jpg", "image/jpeg", jpeg,
        )
        return try {
            connection.requestMethod = "POST"
            connection.doOutput = true
            connection.readTimeout = maxOf(connection.readTimeout, READ_TIMEOUT_MS)  // the tracker answers after reading
            connection.setRequestProperty("Content-Type", "multipart/form-data; boundary=$boundary")
            connection.setRequestProperty("X-Expense-App", "1")
            connection.setFixedLengthStreamingMode(body.size)
            connection.outputStream.use { it.write(body) }
            val result = Sender.classify(connection.responseCode)
            if (result is SendResult.Sent) session.remember(connection)
            result
        } catch (e: IOException) {
            SendResult.Retry(e.message ?: "network error")
        } finally {
            connection.disconnect()
        }
    }

    companion object {
        const val PATH = "/api/photos"
        const val READ_TIMEOUT_MS = 120_000
    }
}
