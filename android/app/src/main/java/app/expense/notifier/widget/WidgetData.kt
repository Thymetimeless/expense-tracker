package app.expense.notifier.widget

import org.json.JSONObject
import java.time.LocalDate
import java.time.format.TextStyle
import java.util.Locale

/** One category's share of a day. [color] is ARGB. */
data class DayPart(val name: String, val color: Int, val total: Long)

data class WidgetDay(val date: String, val total: Long, val parts: List<DayPart>)

/** What the server's `/api/widget` sends: the last 7 days, oldest first and today last, plus the Review count. */
data class WidgetData(val today: String, val pendingCount: Int, val days: List<WidgetDay>) {
    /** The day to show: the one the user tapped while it is still among the 7, else today. */
    fun shown(picked: String?): WidgetDay = days.firstOrNull { it.date == picked } ?: days.last()

    companion object {
        /** Null when there is nothing usable yet (never loaded, or a broken answer). */
        fun parse(json: String?): WidgetData? = try {
            val o = JSONObject(json ?: return null)
            val days = o.getJSONArray("days")
            WidgetData(
                today = o.getString("today"),
                pendingCount = o.optInt("pending_count", 0),
                days = (0 until days.length()).map { i ->
                    val d = days.getJSONObject(i)
                    val parts = d.getJSONArray("parts")
                    WidgetDay(
                        date = d.getString("date"),
                        total = d.getLong("total"),
                        parts = (0 until parts.length()).map { j ->
                            val p = parts.getJSONObject(j)
                            DayPart(p.getString("name"), hexColor(p.optString("color")), p.getLong("total"))
                        },
                    )
                },
            ).takeIf { it.days.isNotEmpty() }
        } catch (e: Exception) {
            null
        }

        /** "#RRGGBB" as opaque ARGB; anything else becomes slate grey. Plain code, so it also runs in unit tests. */
        fun hexColor(hex: String?): Int {
            val digits = hex?.removePrefix("#")?.takeIf { it.length == 6 } ?: return 0xFF64748B.toInt()
            return digits.toLongOrNull(16)?.let { (0xFF000000 or it).toInt() } ?: 0xFF64748B.toInt()
        }
    }
}

object WidgetFormat {
    /** The big number: "฿155", or "฿155.50" when there are satang. */
    fun big(minor: Long): String {
        val baht = String.format(Locale.US, "%,d", minor / 100)
        return if (minor % 100 == 0L) "฿$baht" else "฿$baht." + (minor % 100).toString().padStart(2, '0')
    }

    /** A day tile: whole baht, rounded ("642"), "1.2k" from 10,000 up so it fits a small square. */
    fun tile(minor: Long): String {
        val baht = (minor + 50) / 100
        return if (baht >= 10_000) String.format(Locale.US, "%.1fk", baht / 1000.0) else String.format(Locale.US, "%,d", baht)
    }

    /** "Fri" */
    fun dayName(iso: String): String = LocalDate.parse(iso).dayOfWeek.getDisplayName(TextStyle.SHORT, Locale.US)

    /** "Today · Fri 21 Nov" for today, "Sat 15 Nov" for another day. */
    fun label(iso: String, today: String): String {
        val d = LocalDate.parse(iso)
        val text = "${dayName(iso)} ${d.dayOfMonth} ${d.month.getDisplayName(TextStyle.SHORT, Locale.US)}"
        return if (iso == today) "Today · $text" else text
    }
}

enum class WidgetLayout { QR_ONLY, TODAY_ONLY, QR_AND_SPENDING, SPENDING }

/**
 * Which layout fits the size the user dragged the widget to (dp), like the K PLUS widget: a narrow widget shows the
 * receive-money QR alone (today's amount when no QR is set), a tall one puts the QR beside today's spending.
 */
fun layoutFor(widthDp: Float, heightDp: Float, hasQr: Boolean): WidgetLayout = when {
    widthDp < 200f -> if (hasQr) WidgetLayout.QR_ONLY else WidgetLayout.TODAY_ONLY
    heightDp >= 220f && hasQr -> WidgetLayout.QR_AND_SPENDING
    else -> WidgetLayout.SPENDING
}

/** How long a tapped day stays on the widget before it shows today again. */
const val PICK_MS = 5 * 60 * 1000L

/** The tapped day while it is fresh (under 5 minutes old), else null (today). */
fun freshPick(picked: String?, pickedAt: Long?, now: Long): String? =
    picked?.takeIf { it.isNotEmpty() && pickedAt != null && now - pickedAt < PICK_MS }
