package app.expense.notifier.ui

import java.util.Locale

/** How numbers, dates and names are shown. Pure, so it is unit tested. Matches the website's filters. */
object Format {
    private val MONTHS = listOf("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

    /** Whole minor units (satang) as "12,345.67". */
    fun minor(amount: Long): String {
        val abs = kotlin.math.abs(amount)
        val sign = if (amount < 0) "-" else ""
        return sign + String.format(Locale.US, "%,d", abs / 100) + "." + (abs % 100).toString().padStart(2, '0')
    }

    /** "9 Nov 26": the heading above one day's entries, as the K PLUS app writes it. */
    fun dayHeader(iso: String): String {
        val date = java.time.LocalDate.parse(iso)
        return "${date.dayOfMonth} ${MONTHS[date.monthValue - 1]} ${iso.substring(2, 4)}"
    }

    /** "2026-11" as "November 2026": one choice of the Period list. */
    fun longMonth(month: String): String = runCatching {
        java.time.YearMonth.parse(month).format(java.time.format.DateTimeFormatter.ofPattern("MMMM yyyy", Locale.US))
    }.getOrDefault(month)

    /** The months of the Period list, newest first: [current] back two years, and further back to [selected] if older. */
    fun periodMonths(current: String, selected: String): List<String> {
        val now = java.time.YearMonth.parse(current)
        val oldest = minOf(now.minusMonths(23), runCatching { java.time.YearMonth.parse(selected) }.getOrDefault(now))
        return generateSequence(now) { it.minusMonths(1) }.takeWhile { it >= oldest }.map { it.toString() }.toList()
    }

    /** Today as YYYY-MM-DD, on this phone's clock. */
    fun today(): String = java.time.LocalDate.now().toString()

    /** Minor units as the plain text a form field takes: "245.50", no separators. */
    fun plain(amount: Long): String = (amount / 100).toString() + "." + (amount % 100).toString().padStart(2, '0')

    /** "+1,200.00" for income and "-250.00" for expense, as the website's lists show amounts. */
    fun signed(direction: String, amount: Long): String = (if (direction == "income") "+" else "-") + minor(amount)

    /** "2026-11" as "Nov 2026", or just "Nov" when [short]. */
    fun monthLabel(month: String, short: Boolean = false): String {
        val name = MONTHS.getOrNull((month.substring(5, 7).toIntOrNull() ?: 0) - 1) ?: return month
        return if (short) name else "$name ${month.substring(0, 4)}"
    }

    /** "Tue 10 Nov 2026" for a date field; the raw text when it is not a date. */
    fun longDate(iso: String): String = runCatching {
        java.time.LocalDate.parse(iso).format(java.time.format.DateTimeFormatter.ofPattern("EEE d MMM yyyy", Locale.US))
    }.getOrDefault(iso)

    /** "Nov 9", or "Today" when [iso] is [today] (both YYYY-MM-DD). */
    fun shortDay(iso: String, today: String): String {
        if (iso == today) return "Today"
        val month = MONTHS.getOrNull((iso.substring(5, 7).toIntOrNull() ?: 0) - 1) ?: return iso
        return "$month ${iso.substring(8, 10).toInt()}"
    }

    /** "5 Nov 16:20" in this phone's time zone for an ISO timestamp from the server; the raw text if it cannot be read. */
    fun sourceTime(iso: String?): String? = iso?.let {
        runCatching {
            java.time.OffsetDateTime.parse(it).atZoneSameInstant(java.time.ZoneId.systemDefault())
                .format(java.time.format.DateTimeFormatter.ofPattern("d MMM HH:mm", Locale.US))
        }.getOrDefault(it.take(16).replace('T', ' '))
    }

    /**
     * The label under the amount: how the receipt or the owner says it was paid, else a card payment found by the bank
     * check (a bank mail or a slip proves a transfer, no bank mail means a card). QR counts as a transfer.
     */
    fun paymentLabel(payment: String?, cardCheck: String?): String? = when (payment ?: cardCheck) {
        "card" -> "Card payment"
        "cash" -> "Cash"
        "transfer", "qr" -> "Transfer"
        else -> null  // still waiting for the bank mail, or nothing is known
    }

    private val RIDE = Regex("^(.+?): (.+) to (.+)$")

    /** A ride note "Saver Bike: A to B" as (type, from, to); null for any other note. */
    fun ride(note: String?): Triple<String, String, String>? =
        note?.let { RIDE.find(it) }?.destructured?.let { (type, from, to) -> Triple(type, from, to) }

    /** What to call an entry with no payee: a card payment is named for what it is, anything else is unknown. */
    fun payeeName(counterparty: String?, cardCheck: String?): String =
        counterparty ?: if (cardCheck == "card") "Card payment" else "Unknown payee"

    /** "Nov 5 12:20": the day and, when the source printed one, the exact time. [day] false leaves just the time. */
    fun dayAndTime(iso: String, today: String, time: String?, day: Boolean = true): String =
        listOfNotNull(if (day) shortDay(iso, today) else null, time).joinToString(" ")

    /** True when the note starts with the system's "Card payment" label (the server adds it after the bank mail did not come). */
    fun isCardPayment(note: String?): Boolean = note != null && note.startsWith("Card payment")

    /** The note without the "Card payment" label, which is shown under the amount instead; null when nothing is left. */
    fun noteWithoutCardLabel(note: String?): String? =
        if (isCardPayment(note)) note!!.removePrefix("Card payment").removePrefix(" - ").trim().ifEmpty { null } else note?.takeIf { it.isNotBlank() }

    /** A readable name for where an entry came from: package names of the poller and the bank apps are not for people. */
    fun sourceName(domain: String?): String? = when (domain) {
        "line.kbank" -> "KBank Live"
        "com.kasikorn.retail.mbanking.wap" -> "K PLUS"
        "th.co.truemoney.wallet" -> "TrueMoney"
        else -> domain
    }

    /** First letter in capitals, the rest as it is: seeded lowercase and user-made category names then look alike. */
    fun capFirst(text: String?): String = text?.replaceFirstChar { it.uppercase() }.orEmpty()

    /** The letter for an avatar. A Thai leading vowel or a combining mark alone looks broken, so those are skipped. */
    fun initial(text: String?): String {
        for (ch in text.orEmpty()) {
            if (ch in "เแโใไ") continue
            val type = Character.getType(ch)
            if (type == Character.NON_SPACING_MARK.toInt() || type == Character.COMBINING_SPACING_MARK.toInt() || type == Character.ENCLOSING_MARK.toInt()) continue
            return ch.uppercase()
        }
        return "?"
    }
}
