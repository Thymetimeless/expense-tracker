package app.expense.notifier

import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest

/** A release the server offers. The hash is measured by the server and checked again after download. */
data class UpdateInfo(
    val versionCode: Long,
    val versionName: String,
    val sizeBytes: Long,
    val sha256: String,
    val notes: String,
) {
    fun toJson(): String = JSONObject()
        .put("version_code", versionCode).put("version_name", versionName)
        .put("size", sizeBytes).put("sha256", sha256).put("notes", notes).toString()

    companion object {
        const val MAX_SIZE = 50L * 1024 * 1024

        /** Parses the server's answer, or returns null when anything is missing or implausible. */
        fun parse(json: String?): UpdateInfo? {
            if (json.isNullOrBlank()) return null
            return try {
                val o = JSONObject(json)
                val code = o.getLong("version_code")
                val name = o.getString("version_name")
                val size = o.getLong("size")
                val sha = o.getString("sha256").lowercase()
                if (code < 1 || name.isBlank() || size !in 1..MAX_SIZE || !Regex("^[0-9a-f]{64}$").matches(sha)) return null
                UpdateInfo(code, name, size, sha, o.optString("notes", ""))
            } catch (e: Exception) {
                null
            }
        }
    }
}

fun UpdateInfo.isNewerThan(installedVersionCode: Long): Boolean = versionCode > installedVersionCode

fun sha256Hex(file: File): String {
    val digest = MessageDigest.getInstance("SHA-256")
    file.inputStream().use { input ->
        val buffer = ByteArray(64 * 1024)
        while (true) {
            val read = input.read(buffer)
            if (read < 0) break
            digest.update(buffer, 0, read)
        }
    }
    return digest.digest().joinToString("") { "%02x".format(it) }
}

sealed interface UpdateCheck {
    data object UpToDate : UpdateCheck
    data class Available(val info: UpdateInfo) : UpdateCheck
    data class Failed(val reason: String) : UpdateCheck
    data object AuthFailed : UpdateCheck
}

sealed interface DownloadResult {
    data class Ok(val file: File) : DownloadResult
    data class Failed(val reason: String) : DownloadResult
}

/** Asks the tracker whether a newer app exists and downloads it. Pure JVM, so it is unit tested. */
class UpdateClient(
    baseUrl: String,
    private val token: String,
    private val allowInsecure: Boolean = false,
    private val timeoutMs: Int = 15_000,
) {
    private val base = baseUrl.trim().trimEnd('/')

    init {
        require(base.startsWith("https://") || (allowInsecure && base.startsWith("http://"))) {
            "The server address must start with https://"
        }
    }

    private fun open(path: String): HttpURLConnection {
        val connection = URL(base + path).openConnection() as HttpURLConnection
        connection.connectTimeout = timeoutMs
        connection.readTimeout = timeoutMs
        connection.instanceFollowRedirects = false
        connection.setRequestProperty("Authorization", "Bearer $token")
        return connection
    }

    fun check(installedVersionCode: Long): UpdateCheck {
        return try {
            val connection = open("/api/app/latest")
            try {
                when (val code = connection.responseCode) {
                    200 -> {
                        val info = UpdateInfo.parse(connection.inputStream.bufferedReader().use { it.readText() })
                            ?: return UpdateCheck.Failed("The server sent an unusable answer.")
                        if (info.isNewerThan(installedVersionCode)) UpdateCheck.Available(info) else UpdateCheck.UpToDate
                    }
                    404 -> UpdateCheck.UpToDate  // nothing published yet
                    401, 403 -> UpdateCheck.AuthFailed
                    else -> UpdateCheck.Failed("The server answered $code.")
                }
            } finally {
                connection.disconnect()
            }
        } catch (e: IOException) {
            UpdateCheck.Failed(e.message ?: "network error")
        }
    }

    /** Downloads to [destination] (through a temporary file) and checks size and SHA-256. */
    fun download(info: UpdateInfo, destination: File, onProgress: (Long) -> Unit = {}): DownloadResult {
        val partial = File(destination.path + ".part")
        return try {
            val connection = open("/api/app/download")
            try {
                if (connection.responseCode != 200) {
                    return DownloadResult.Failed("The server answered ${connection.responseCode}.")
                }
                var total = 0L
                partial.outputStream().use { out ->
                    connection.inputStream.use { input ->
                        val buffer = ByteArray(64 * 1024)
                        while (true) {
                            val read = input.read(buffer)
                            if (read < 0) break
                            total += read
                            if (total > info.sizeBytes) return DownloadResult.Failed("The file is larger than announced.")
                            out.write(buffer, 0, read)
                            onProgress(total)
                        }
                    }
                }
                if (total != info.sizeBytes) return DownloadResult.Failed("The download was cut short.")
                if (sha256Hex(partial) != info.sha256) return DownloadResult.Failed("The file failed its integrity check.")
                destination.delete()
                if (!partial.renameTo(destination)) return DownloadResult.Failed("Could not save the file.")
                DownloadResult.Ok(destination)
            } finally {
                connection.disconnect()
            }
        } catch (e: IOException) {
            DownloadResult.Failed(e.message ?: "network error")
        } finally {
            partial.delete()
        }
    }
}
