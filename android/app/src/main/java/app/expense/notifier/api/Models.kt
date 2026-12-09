package app.expense.notifier.api

import org.json.JSONArray
import org.json.JSONObject

// What the tracker's /api answers, as plain data. Money is whole minor units (satang). Parsing is plain JVM code.

internal fun JSONObject.str(key: String): String? = if (isNull(key)) null else getString(key)
internal fun JSONObject.dbl(key: String): Double? = if (isNull(key)) null else getDouble(key)
internal fun JSONObject.int(key: String): Int? = if (isNull(key)) null else getInt(key)
internal fun JSONArray.objects(): List<JSONObject> = List(length()) { getJSONObject(it) }
internal fun JSONObject.list(key: String): List<JSONObject> = if (isNull(key)) emptyList() else getJSONArray(key).objects()

data class Entry(
    val id: String,
    val direction: String,
    val amountMinor: Long,
    val occurredOn: String,
    val counterparty: String?,
    val category: String?,
    val categorySuggested: Boolean,
    val note: String?,
    val status: String,
    val source: String?,
    val possibleDuplicate: Boolean,
    val offset: Boolean,
    val uncounted: String? = null,
    val expected: String? = null,
    val countsIn: String? = null,  // YYYY-MM when the owner moved this income to another month  // "due": a recurring charge waiting for the real payment, "late": past its window  // why the entry is in no total ("Own transfer", "Paid from TrueMoney")
    val categoryColor: String? = null,
    val cardWaitUntil: String? = null,
    val time: String? = null,
    val cardCheck: String? = null,
    val payment: String? = null,
    val account: String? = null,  // the bank account's name ("CU"), or "...1234" when it has none
) {
    val pending: Boolean get() = status == "pending_review"
    val income: Boolean get() = direction == "income"

    companion object {
        fun parse(o: JSONObject) = Entry(
            id = o.getString("id"),
            direction = o.getString("direction"),
            amountMinor = o.getLong("amount_minor"),
            occurredOn = o.getString("occurred_on"),
            counterparty = o.str("counterparty"),
            category = o.str("category"),
            categorySuggested = o.optBoolean("category_suggested"),
            note = o.str("note"),
            status = o.getString("status"),
            source = o.str("source"),
            possibleDuplicate = o.optBoolean("possible_duplicate"),
            offset = o.optBoolean("offset"),
            uncounted = o.str("uncounted"),
            expected = o.str("expected"),
            countsIn = o.str("counts_in"),
            categoryColor = o.str("category_color"),
            cardWaitUntil = o.str("card_wait_until"),
            time = o.str("time"),
            cardCheck = o.str("card_check"),
            payment = o.str("payment"),
            account = o.str("account"),
        )
    }
}

/** One thing an entry was built from: "KBank Live (LINE)", "Slip photo" ... [at] is when that source arrived. */
data class EntrySource(val label: String, val at: String?)

/** An entry opened on its own: the entry plus where it came from, its reference and its exact time. */
data class EntryDetail(
    val entry: Entry, val ref: String?, val time: String?, val sources: List<EntrySource>, val rememberCategory: Boolean = false,
    val joined: List<Similar> = emptyList(),
)

data class SubTotal(val name: String, val total: Long)

data class CategoryGroup(val name: String, val total: Long, val pct: Double, val color: String, val children: List<SubTotal>)

data class Breakdown(val total: Long, val groups: List<CategoryGroup>) {
    companion object {
        fun parse(o: JSONObject) = Breakdown(
            total = o.getLong("total"),
            groups = o.list("groups").map { g ->
                CategoryGroup(
                    name = g.getString("name"),
                    total = g.getLong("total"),
                    pct = g.getDouble("pct"),
                    color = g.getString("color"),
                    children = g.list("children").map { SubTotal(it.getString("name"), it.getLong("total")) },
                )
            },
        )
    }
}

data class MonthTotal(val month: String, val income: Long, val expense: Long) {
    companion object {
        fun parse(o: JSONObject) = MonthTotal(o.getString("month"), o.getLong("income"), o.getLong("expense"))
    }
}

data class Home(
    val month: String,
    val prevMonth: String,
    val nextMonth: String?,
    val income: Long,
    val expense: Long,
    val net: Long,
    val incomeCount: Int,
    val expenseChange: Double?,
    val kept: Int?,
    val spentToday: Long,
    val spentTodayCount: Int,
    val confirmableCount: Int,
    val pendingCount: Int,
    val mailProblems: List<String>,
    /** Slip and mail reading keeps failing (agy); null when it works. */
    val readerProblem: String? = null,
    val recent: List<Entry>,
    val breakdown: Breakdown,
    val months: List<MonthTotal>,
) {
    companion object {
        fun parse(o: JSONObject) = Home(
            month = o.getString("month"),
            prevMonth = o.getString("prev_month"),
            nextMonth = o.str("next_month"),
            income = o.getLong("income"),
            expense = o.getLong("expense"),
            net = o.getLong("net"),
            incomeCount = o.getInt("income_count"),
            expenseChange = o.dbl("expense_change"),
            kept = o.int("kept"),
            spentToday = o.getLong("spent_today"),
            spentTodayCount = o.getInt("spent_today_count"),
            confirmableCount = o.getInt("confirmable_count"),
            pendingCount = o.getInt("pending_count"),
            mailProblems = o.optJSONArray("mail_problems")?.let { a -> List(a.length()) { a.getString(it) } } ?: emptyList(),
            readerProblem = o.str("reader_problem"),
            recent = o.list("recent").map(Entry::parse),
            breakdown = Breakdown.parse(o.getJSONObject("breakdown")),
            months = o.list("months").map(MonthTotal::parse),
        )
    }
}

data class Day(val date: String, val spent: Long, val rows: List<Entry>)

data class EntriesFilter(
    val q: String = "",
    val category: String = "",
    val direction: String = "",
    val status: String = "",
    val minAmount: String = "",
    val maxAmount: String = "",
)

data class EntriesPage(
    val month: String,
    val prevMonth: String,
    val nextMonth: String?,
    val income: Long,
    val expense: Long,
    val net: Long,
    val count: Int,
    val days: List<Day>,
    val filterError: String?,
    val months: List<String> = emptyList(),
) {
    companion object {
        fun parse(o: JSONObject) = EntriesPage(
            month = o.getString("month"),
            prevMonth = o.getString("prev_month"),
            nextMonth = o.str("next_month"),
            income = o.getLong("income"),
            expense = o.getLong("expense"),
            net = o.getLong("net"),
            count = o.getInt("count"),
            days = o.list("days").map { d -> Day(d.getString("date"), d.getLong("spent"), d.list("rows").map(Entry::parse)) },
            filterError = o.str("filter_error"),
            months = o.optJSONArray("months")?.strings().orEmpty(),
        )
    }
}

/** An entry that might be the same payment as a waiting one: enough to recognise it without opening it. */
data class Similar(
    val id: String,
    val occurredOn: String,
    val time: String?,
    val counterparty: String?,
    val direction: String,
    val amountMinor: Long,
    val confirmed: Boolean,
    val sources: List<String>,
    val cardCheck: String? = null,
) {
    companion object {
        fun parse(o: JSONObject) = Similar(
            o.getString("id"), o.getString("occurred_on"), o.str("occurred_time"), o.str("counterparty"),
            o.getString("direction"), o.getLong("amount_minor"), o.getString("status") == "confirmed",
            o.getJSONArray("sources").let { a -> List(a.length()) { i -> a.getString(i) } },
            o.str("card_check"),
        )
    }
}

data class ReviewItem(
    val entry: Entry, val srcSubject: String?, val srcDomain: String?, val txnRef: String?, val similar: List<Similar>,
    val time: String? = null, val sources: List<String> = emptyList(),
)

data class MailDetail(val id: String, val subject: String?, val senderDomain: String?, val receivedAt: String)

data class ReviewQueue(val pending: List<ReviewItem>, val details: List<MailDetail>, val confirmableCount: Int) {
    companion object {
        fun parse(o: JSONObject) = ReviewQueue(
            pending = o.list("pending").map { p ->
                val e = p.getJSONObject("entry")
                ReviewItem(
                    entry = Entry.parse(e),
                    srcSubject = e.str("src_subject"),
                    srcDomain = e.str("src_domain"),
                    txnRef = e.str("txn_ref"),
                    time = e.str("time"),
                    sources = e.optJSONArray("sources")?.let { a -> List(a.length()) { i -> a.getString(i) } } ?: emptyList(),
                    similar = p.list("similar").map { Similar.parse(it) },
                )
            },
            details = o.list("details").map { MailDetail(it.getString("id"), it.str("subject"), it.str("sender_domain"), it.getString("received_at")) },
            confirmableCount = o.getInt("confirmable_count"),
        )
    }
}

data class Payee(val name: String, val count: Int, val total: Long)

data class Stats(
    val month: String,
    val span: Int,
    val rangeStart: String,
    val prevMonth: String,
    val nextMonth: String?,
    val income: Long,
    val expense: Long,
    val net: Long,
    val expenseBreakdown: Breakdown,
    val incomeBreakdown: Breakdown,
    val months: List<MonthTotal>,
    val payees: List<Payee>,
) {
    companion object {
        fun parse(o: JSONObject): Stats {
            val totals = o.getJSONObject("totals")
            return Stats(
                month = o.getString("month"),
                span = o.getInt("span"),
                rangeStart = o.getString("range_start"),
                prevMonth = o.getString("prev_month"),
                nextMonth = o.str("next_month"),
                income = totals.getLong("income"),
                expense = totals.getLong("expense"),
                net = totals.getLong("net"),
                expenseBreakdown = Breakdown.parse(o.getJSONObject("expense")),
                incomeBreakdown = Breakdown.parse(o.getJSONObject("income")),
                months = o.list("months").map(MonthTotal::parse),
                payees = o.list("payees").map { Payee(it.getString("name"), it.getInt("n"), it.getLong("total")) },
            )
        }
    }
}

data class CategoryNode(val name: String, val direction: String, val color: String?)

/** What the Add and Edit forms send. [amount] is typed text such as "245.50"; the server checks it like the web form. */
data class EntryDraft(
    val direction: String = "expense",
    val amount: String = "",
    val occurredOn: String = "",
    val counterparty: String = "",
    val category: String = "",
    val note: String = "",
    /** card, cash, qr, transfer or empty (not set). */
    val payment: String = "",
    /** Income only: count it in the month after its date (a salary paid on the last day). */
    val countsNextMonth: Boolean = false,
    /** "Always use this category for this payee". Null: not shown or not touched, so the server leaves the rule alone. */
    val rememberCategory: Boolean? = null,
) {
    fun toJson(): JSONObject = JSONObject()
        .put("direction", direction).put("amount", amount).put("occurred_on", occurredOn)
        .put("counterparty", counterparty).put("category", category).put("note", note).put("payment", payment)
        .put("counts_next_month", countsNextMonth)
        .apply { rememberCategory?.let { put("remember_category", it) } }
}

data class AddResult(val duplicate: Boolean, val month: String)

/** One line of the Status page. [level] is ok, warn, fail or info. */
data class StatusCheck(val name: String, val level: String, val detail: String)

data class StatusReport(val startedAt: String?, val worst: String, val checks: List<StatusCheck>)

/** One category's share of a day (widget rules: confirmed and pending expenses). [color] is "#RRGGBB". */
data class DayPart(val name: String, val color: String, val total: Long, val count: Int)

/** A day opened from the widget: its spending by category and every entry of that day. */
data class DayDetail(val date: String, val total: Long, val parts: List<DayPart>, val entries: List<Entry>) {
    companion object {
        fun parse(o: JSONObject) = DayDetail(
            date = o.getString("date"),
            total = o.getLong("total"),
            parts = o.list("parts").map { DayPart(it.getString("name"), it.getString("color"), it.getLong("total"), it.getInt("count")) },
            entries = o.list("entries").map { Entry.parse(it) },
        )
    }
}
