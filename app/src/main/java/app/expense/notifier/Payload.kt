package app.expense.notifier

import org.json.JSONObject

/** Builds the JSON body the server expects at POST /api/notifications. No Android classes here, so it is unit tested. */
object Payload {
    const val MAX_TITLE = 300
    const val MAX_TEXT = 3000
    const val MAX_KEY = 300

    /** The most complete text of a notification: expanded text, else the inbox lines, else the short text. */
    fun pickText(text: CharSequence?, bigText: CharSequence?, lines: Array<CharSequence>?): String {
        val big = bigText?.toString()?.trim().orEmpty()
        if (big.isNotEmpty()) return big
        val joined = lines?.joinToString("\n") { it.toString().trim() }?.trim().orEmpty()
        if (joined.isNotEmpty()) return joined
        return text?.toString()?.trim().orEmpty()
    }

    fun build(pkg: String, title: String?, text: String?, postedAtMs: Long, key: String?): String {
        val body = JSONObject()
        body.put("package", pkg)
        body.put("title", (title ?: "").trim().take(MAX_TITLE))
        body.put("text", (text ?: "").trim().take(MAX_TEXT))
        body.put("posted_at", postedAtMs)
        if (!key.isNullOrBlank()) body.put("key", "$key|$postedAtMs".take(MAX_KEY))
        return body.toString()
    }
}
