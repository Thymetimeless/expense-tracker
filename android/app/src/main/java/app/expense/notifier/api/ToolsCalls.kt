package app.expense.notifier.api

import org.json.JSONObject
import java.net.URLEncoder

// One function per action of the tools screens. Each blocks: call them through AppViewModel.call.

private fun seg(id: String) = URLEncoder.encode(id, "UTF-8")

// ---- categories ---------------------------------------------------------------------------------

fun ApiClient.categoryTree(): CategoryAdmin {
    val o = get("/api/categories/tree")
    val palette = o.getJSONArray("palette").let { a -> List(a.length()) { a.getString(it) } }
    return CategoryAdmin(palette, o.list("groups").map { CategoryAdminNode.parse(it) })
}

fun ApiClient.createCategory(name: String, direction: String, color: String?) {
    post("/api/categories", JSONObject().put("name", name).put("direction", direction).put("color", color ?: ""))
}

fun ApiClient.renameCategory(id: Long, name: String) {
    put("/api/categories/$id", JSONObject().put("name", name))
}

fun ApiClient.hideCategory(id: Long, hidden: Boolean) {
    post("/api/categories/$id/hide", JSONObject().put("hidden", hidden))
}

fun ApiClient.setCategoryColor(id: Long, color: String) {
    post("/api/categories/$id/color", JSONObject().put("color", color))
}

fun ApiClient.deleteCategory(id: Long) {
    delete("/api/categories/$id")
}

// ---- recurring entries ----------------------------------------------------------------------------

fun ApiClient.rules(): Rules = get("/api/recurring").let { o -> Rules(o.list("rules").map(Rule::parse), o.getString("today")) }

/** Saves a rule; returns how many entries it created straight away (a rule that starts today is due now). */
fun ApiClient.addRule(draft: RuleDraft): Int = post("/api/recurring", draft.toJson()).getInt("created")

fun ApiClient.runRules(): Int = post("/api/recurring/run").getInt("created")

fun ApiClient.pauseRule(id: Long, active: Boolean) {
    post("/api/recurring/$id/pause", JSONObject().put("active", active))
}

fun ApiClient.deleteRule(id: Long) {
    delete("/api/recurring/$id")
}

// ---- phone notifications and photo albums --------------------------------------------------------------

fun ApiClient.devices(): Devices = get("/api/devices").let { o ->
    Devices(
        apps = o.list("apps").map { AllowedApp(it.getString("package"), it.str("label")) },
        albums = o.getJSONArray("albums").strings(),
        disabled = o.str("disabled"),
    )
}

fun ApiClient.addApp(packageName: String, label: String) {
    post("/api/devices/apps", JSONObject().put("package", packageName).put("label", label))
}

fun ApiClient.removeApp(packageName: String) {
    post("/api/devices/apps/remove", JSONObject().put("package", packageName))
}

fun ApiClient.addAlbum(album: String) {
    post("/api/devices/albums", JSONObject().put("album", album))
}

fun ApiClient.removeAlbum(album: String) {
    post("/api/devices/albums/remove", JSONObject().put("album", album))
}

// ---- statement import ------------------------------------------------------------------------------------

fun ApiClient.imports(): List<ImportBatch> = get("/api/imports").list("batches").map { b ->
    val result = if (b.isNull("result")) null else b.getJSONObject("result")
    ImportBatch(b.getString("id"), b.str("filename"), b.getString("status"), b.getString("created_at"), result?.optInt("created"), result?.optInt("duplicates"))
}

/** Uploads a CSV, Excel or PDF statement. [password] only opens a PDF and is never stored. Returns the import's id. */
fun ApiClient.uploadImport(filename: String, data: ByteArray, password: String): String =
    upload("/api/imports", mapOf("password" to password), filename, "application/octet-stream", data).getString("batch_id")

fun ApiClient.importView(batchId: String, preset: Long? = null): ImportView {
    val o = get("/api/imports/" + seg(batchId) + query("preset" to preset?.toString()))
    return if (o.getString("status") == "mapping") {
        ImportView.Mapping(
            ImportMapping(
                filename = o.str("filename"),
                columns = o.list("columns").map { ImportColumn(it.getInt("index"), it.getString("label")) },
                preview = o.getJSONArray("preview").let { rows -> List(rows.length()) { rows.getJSONArray(it).strings() } },
                totalRows = o.getInt("total_rows"),
                mapping = ColumnMapping.parse(o.getJSONObject("mapping")),
                presets = o.list("presets").map { Preset(it.getLong("id"), it.getString("name")) },
            ),
        )
    } else {
        val counts = o.getJSONObject("counts")
        ImportView.Done(ImportDone(o.getString("status"), o.str("filename"), ImportResult.parse(o.getJSONObject("result")), counts.getInt("waiting"), counts.getInt("clean")))
    }
}

fun ApiClient.runImport(batchId: String, mapping: ColumnMapping, presetName: String): ImportResult =
    ImportResult.parse(post("/api/imports/" + seg(batchId) + "/run", mapping.toJson(presetName)).getJSONObject("result"))

fun ApiClient.confirmImport(batchId: String): Int = post("/api/imports/" + seg(batchId) + "/confirm").getInt("confirmed")

fun ApiClient.undoImport(batchId: String): Int = post("/api/imports/" + seg(batchId) + "/undo").getInt("removed")

// ---- receipt photos ----------------------------------------------------------------------------------------

fun ApiClient.receipts(): ReceiptsInfo = get("/api/receipts").let { o ->
    ReceiptsInfo(o.str("disabled"), o.list("pending").map { PendingReceipt(it.getString("id"), it.getString("created_at")) })
}

/** Sends a receipt photo; the tracker reads it before it answers (5 to 20 seconds). Returns the upload's id. */
fun ApiClient.uploadReceipt(jpeg: ByteArray): String = upload("/api/receipts", emptyMap(), "receipt.jpg", "image/jpeg", jpeg).getString("id")

fun ApiClient.receipt(id: String): Reading = get("/api/receipts/" + seg(id)).let { o ->
    Reading(id, null, parseDraft(o.getJSONObject("values")), o.getJSONArray("warnings").strings(), o.optString("reason"), o.getBoolean("has_image"))
}

fun ApiClient.receiptImage(id: String): ByteArray = getBytes("/api/receipts/" + seg(id) + "/image")

fun ApiClient.saveReceipt(id: String, draft: EntryDraft): AddResult =
    post("/api/receipts/" + seg(id) + "/save", draft.toJson()).let { AddResult(it.getBoolean("duplicate"), it.getString("month")) }

fun ApiClient.discardReceipt(id: String) {
    post("/api/receipts/" + seg(id) + "/discard")
}

// ---- mails that need details ---------------------------------------------------------------------------------

fun ApiClient.inbox(id: String): Reading = get("/api/inbox/" + seg(id)).let { o ->
    Reading(id, o.str("subject"), parseDraft(o.getJSONObject("values")), o.getJSONArray("warnings").strings(), o.optString("reason"), false)
}

fun ApiClient.saveInbox(id: String, draft: EntryDraft) {
    post("/api/inbox/" + seg(id) + "/save", draft.toJson())
}

fun ApiClient.discardInbox(id: String) {
    post("/api/inbox/" + seg(id) + "/discard")
}
