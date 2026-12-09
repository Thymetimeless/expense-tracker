package app.expense.notifier.api

import org.json.JSONArray
import org.json.JSONObject
import java.net.URLEncoder

// One function per screen action. Each blocks, so call them through AppViewModel.call (off the main thread).

internal fun query(vararg params: Pair<String, String?>): String {
    val parts = params.filter { !it.second.isNullOrEmpty() }.map { (k, v) -> k + "=" + URLEncoder.encode(v, "UTF-8") }
    return if (parts.isEmpty()) "" else "?" + parts.joinToString("&")
}

private fun seg(id: String) = URLEncoder.encode(id, "UTF-8")

fun ApiClient.home(month: String? = null): Home = Home.parse(get("/api/home" + query("month" to month)))

fun ApiClient.entries(month: String? = null, filter: EntriesFilter = EntriesFilter()): EntriesPage = EntriesPage.parse(
    get(
        "/api/entries" + query(
            "month" to month, "q" to filter.q, "category" to filter.category, "direction" to filter.direction,
            "status" to filter.status, "min_amount" to filter.minAmount, "max_amount" to filter.maxAmount,
        ),
    ),
)

fun ApiClient.entry(id: String): Entry = Entry.parse(get("/api/entries/" + seg(id)))

/** The entry with its sources and reference, for the edit screen. */
fun ApiClient.entryDetail(id: String): EntryDetail {
    val o = get("/api/entries/" + seg(id))
    return EntryDetail(
        Entry.parse(o), o.str("ref"), o.str("time"),
        o.list("sources").map { EntrySource(it.getString("label"), it.str("at")) },
        o.optBoolean("remember_category", false),
        o.list("joined").map { Similar.parse(it) },
    )
}

fun ApiClient.addEntry(draft: EntryDraft): AddResult {
    val reply = post("/api/entries", draft.toJson())
    return AddResult(reply.getBoolean("duplicate"), reply.getString("month"))
}

fun ApiClient.updateEntry(id: String, draft: EntryDraft): Entry = Entry.parse(put("/api/entries/" + seg(id), draft.toJson()))

fun ApiClient.deleteEntry(id: String) {
    delete("/api/entries/" + seg(id))
}

/** The tracker's own health report. Needs a sign-in. */
fun ApiClient.statusReport(): StatusReport {
    val o = get("/api/status")
    return StatusReport(
        o.str("started_at"), o.getString("worst"),
        o.list("checks").map { StatusCheck(it.getString("name"), it.getString("level"), it.getString("detail")) },
    )
}

/** One real call to the reader on the server; returns the server's own words about the result. */
fun ApiClient.testReader(): String = post("/api/status/test-reader").getString("message")

/** Answers without a sign-in: proves the server process is up and says when it started. */
fun ApiClient.healthz(): String? = get("/healthz").str("started_at")

fun ApiClient.review(): ReviewQueue = ReviewQueue.parse(get("/api/review"))

fun ApiClient.confirm(id: String) {
    post("/api/entries/" + seg(id) + "/confirm")
}

fun ApiClient.reject(id: String) {
    post("/api/entries/" + seg(id) + "/reject")
}

fun ApiClient.joinCandidates(id: String): List<Similar> =
    get("/api/entries/" + seg(id) + "/join-candidates").list("candidates").map { Similar.parse(it) }

fun ApiClient.join(id: String, child: String) {
    post("/api/entries/" + seg(id) + "/join", JSONObject().put("child", child))
}

fun ApiClient.unjoin(id: String, child: String) {
    post("/api/entries/" + seg(id) + "/unjoin", JSONObject().put("child", child))
}

fun ApiClient.merge(id: String, target: String) {
    post("/api/entries/" + seg(id) + "/merge", JSONObject().put("target", target))
}

/** Confirms every pending entry that is not a possible duplicate; returns how many were confirmed. */
fun ApiClient.confirmAll(): Int = post("/api/review/confirm-all").getInt("confirmed")

fun ApiClient.stats(month: String? = null, span: Int = 1): Stats = Stats.parse(get("/api/stats" + query("month" to month, "span" to span.toString())))

/** The category tree for a picker. [current] keeps an old, hidden category visible when editing an entry that uses it. */
fun ApiClient.categories(current: String = ""): List<CategoryNode> {
    val groups: JSONArray = get("/api/categories" + query("current" to current)).getJSONArray("groups")
    return groups.objects().map { g -> CategoryNode(g.getString("name"), g.getString("direction"), g.str("color")) }
}

/** The home-screen widget's data as the raw JSON text (stored as is, parsed by WidgetData). */
fun ApiClient.widget(): String = get("/api/widget").toString()

/** One day (YYYY-MM-DD) as the widget counts it, with all of its entries. */
fun ApiClient.day(date: String): DayDetail = DayDetail.parse(get("/api/day?date=" + seg(date)))
