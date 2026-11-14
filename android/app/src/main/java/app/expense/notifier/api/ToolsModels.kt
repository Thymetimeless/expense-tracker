package app.expense.notifier.api

import org.json.JSONArray
import org.json.JSONObject

// Models for the tools screens: categories, recurring entries, phone sync, statement import, receipt photos, mails.

data class CategoryAdminNode(
    val id: Long,
    val name: String,
    val hidden: Boolean,
    val count: Int,
    val direction: String,
    val color: String,
) {
    companion object {
        fun parse(o: JSONObject): CategoryAdminNode = CategoryAdminNode(
            id = o.getLong("id"),
            name = o.getString("name"),
            hidden = o.getBoolean("hidden"),
            count = o.getInt("count"),
            direction = o.getString("direction"),
            color = o.optString("color", "#6B7280"),
        )
    }
}

/** The colours a category can have, and the categories themselves. */
data class CategoryAdmin(val palette: List<String>, val groups: List<CategoryAdminNode>)

data class Rule(
    val id: Long,
    val direction: String,
    val amountMinor: Long,
    val counterparty: String?,
    val category: String?,
    val note: String?,
    val frequency: String,
    val startDate: String,
    val endDate: String?,
    val autoConfirm: Boolean,
    val active: Boolean,
    val waitForCharge: Boolean = false,
    val next: String?,
) {
    companion object {
        fun parse(o: JSONObject) = Rule(
            id = o.getLong("id"), direction = o.getString("direction"), amountMinor = o.getLong("amount_minor"),
            counterparty = o.str("counterparty"), category = o.str("category"), note = o.str("note"),
            frequency = o.getString("frequency"), startDate = o.getString("start_date"), endDate = o.str("end_date"),
            autoConfirm = o.getBoolean("auto_confirm"), active = o.getBoolean("active"), next = o.str("next"),
            waitForCharge = o.optBoolean("wait_for_charge"),
        )
    }
}

data class RuleDraft(
    val direction: String = "expense",
    val amount: String = "",
    val counterparty: String = "",
    val category: String = "",
    val note: String = "",
    val frequency: String = "monthly",
    val startDate: String = "",
    val endDate: String = "",
    val autoConfirm: Boolean = false,
    val waitForCharge: Boolean = false,
) {
    fun toJson(): JSONObject = JSONObject()
        .put("direction", direction).put("amount", amount).put("counterparty", counterparty).put("category", category)
        .put("note", note).put("frequency", frequency).put("start_date", startDate).put("end_date", endDate)
        .put("auto_confirm", autoConfirm).put("wait_for_charge", waitForCharge)
}

data class Rules(val rules: List<Rule>, val today: String)

data class AllowedApp(val packageName: String, val label: String?)

data class Devices(val apps: List<AllowedApp>, val albums: List<String>, val disabled: String?)

data class ImportBatch(val id: String, val filename: String?, val status: String, val createdAt: String, val created: Int?, val duplicates: Int?)

data class ImportColumn(val index: Int, val label: String)

data class Preset(val id: Long, val name: String)

/** How the columns of an uploaded file are read. Column numbers are 0-based; null means "none". */
data class ColumnMapping(
    val hasHeader: Boolean = true,
    val dateCol: Int? = null,
    val descriptionCol: Int? = null,
    val refCol: Int? = null,
    val amountMode: String = "signed",
    val amountCol: Int? = null,
    val debitCol: Int? = null,
    val creditCol: Int? = null,
    val negativeIsExpense: Boolean = true,
    val dateOrder: String = "auto",
) {
    fun toJson(presetName: String): JSONObject {
        val o = JSONObject()
            .put("has_header", hasHeader).put("amount_mode", amountMode).put("negative_is_expense", negativeIsExpense)
            .put("date_order", dateOrder).put("preset_name", presetName)
        listOf("date_col" to dateCol, "description_col" to descriptionCol, "ref_col" to refCol, "amount_col" to amountCol, "debit_col" to debitCol, "credit_col" to creditCol)
            .forEach { (k, v) -> o.put(k, v ?: JSONObject.NULL) }
        return o
    }

    companion object {
        fun parse(o: JSONObject) = ColumnMapping(
            hasHeader = o.getBoolean("has_header"), dateCol = o.int("date_col"), descriptionCol = o.int("description_col"),
            refCol = o.int("ref_col"), amountMode = o.getString("amount_mode"), amountCol = o.int("amount_col"),
            debitCol = o.int("debit_col"), creditCol = o.int("credit_col"), negativeIsExpense = o.getBoolean("negative_is_expense"),
            dateOrder = o.getString("date_order"),
        )
    }
}

data class ImportMapping(
    val filename: String?,
    val columns: List<ImportColumn>,
    val preview: List<List<String>>,
    val totalRows: Int,
    val mapping: ColumnMapping,
    val presets: List<Preset>,
)

data class ImportResult(
    val created: Int,
    val flagged: Int,
    val duplicates: Int,
    val skipped: Int,
    val leftOut: Int,
    val offset: Int,
    val skippedExamples: List<String>,
    val merged: Int = 0,
    val amountDiffers: List<String> = emptyList(),
) {
    companion object {
        fun parse(o: JSONObject) = ImportResult(
            created = o.optInt("created"), flagged = o.optInt("flagged"), duplicates = o.optInt("duplicates"),
            skipped = o.optInt("skipped"), leftOut = o.optInt("left_out"), offset = o.optInt("offset"), merged = o.optInt("merged"),
            amountDiffers = o.optJSONArray("amount_differs")?.let { a -> List(a.length()) { a.getString(it) } } ?: emptyList(),
            skippedExamples = o.optJSONArray("skipped_examples")?.let { a -> List(a.length()) { a.getString(it) } } ?: emptyList(),
        )
    }
}

data class ImportDone(val status: String, val filename: String?, val result: ImportResult, val waiting: Int, val clean: Int)

sealed interface ImportView {
    data class Mapping(val value: ImportMapping) : ImportView
    data class Done(val value: ImportDone) : ImportView
}

data class PendingReceipt(val id: String, val createdAt: String)

data class ReceiptsInfo(val disabled: String?, val pending: List<PendingReceipt>)

/** A receipt or mail read by the reader, for the owner to check: the fields, and what looked doubtful. */
data class Reading(val id: String, val title: String?, val draft: EntryDraft, val warnings: List<String>, val reason: String, val hasImage: Boolean)

internal fun parseDraft(values: JSONObject): EntryDraft = EntryDraft(
    direction = values.str("direction")?.takeIf { it == "income" || it == "expense" } ?: "expense",
    amount = values.str("amount").orEmpty(),
    occurredOn = values.str("occurred_on").orEmpty(),
    counterparty = values.str("counterparty").orEmpty(),
    category = values.str("category").orEmpty(),
    note = values.str("note").orEmpty(),
)

internal fun JSONArray.strings(): List<String> = List(length()) { getString(it) }
