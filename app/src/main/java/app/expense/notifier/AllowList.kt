package app.expense.notifier

import org.json.JSONObject
import java.io.IOException

sealed interface AppsResult {
    data class Ok(val packages: Set<String>) : AppsResult
    data object AuthFailed : AppsResult
    data class Failed(val reason: String) : AppsResult
}

/** The apps whose notifications are forwarded. The list lives on the tracker; the phone sends nothing else. */
object AllowList {
    /** Parses `{"packages": ["com.a.b", ...]}` (or the same shape under another [key]), or returns null when the answer is not that. */
    fun parse(json: String?, key: String = "packages"): Set<String>? = try {
        val array = JSONObject(json ?: return null).getJSONArray(key)
        (0 until array.length()).map { array.getString(it) }.filter { it.isNotBlank() }.toSet()
    } catch (e: Exception) {
        null
    }

    fun fetch(session: Session, path: String = "/api/notifications/apps", key: String = "packages"): AppsResult {
        return try {
            val connection = session.open(path) ?: return AppsResult.AuthFailed
            try {
                when (val code = connection.responseCode) {
                    200 -> {
                        session.remember(connection)
                        val packages = parse(connection.inputStream.bufferedReader().use { it.readText() }, key)
                            ?: return AppsResult.Failed("The server sent an unusable answer.")
                        AppsResult.Ok(packages)
                    }
                    401, 403 -> AppsResult.AuthFailed
                    else -> AppsResult.Failed("The server answered $code.")
                }
            } finally {
                connection.disconnect()
            }
        } catch (e: IOException) {
            AppsResult.Failed(e.message ?: "network error")
        }
    }
}
