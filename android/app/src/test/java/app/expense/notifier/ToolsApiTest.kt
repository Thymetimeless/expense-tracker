package app.expense.notifier

import app.expense.notifier.api.ApiClient
import app.expense.notifier.api.ColumnMapping
import app.expense.notifier.api.ImportView
import app.expense.notifier.api.categoryTree
import app.expense.notifier.api.devices
import app.expense.notifier.api.entryDetail
import app.expense.notifier.api.importView
import app.expense.notifier.api.inbox
import app.expense.notifier.api.receipt
import app.expense.notifier.api.rules
import app.expense.notifier.api.runImport
import app.expense.notifier.api.uploadImport
import app.expense.notifier.api.uploadReceipt
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ToolsApiTest {
    private var server: MiniServer? = null

    @After
    fun stop() {
        server?.stop()
    }

    private fun client(handler: (Seen) -> Reply): ApiClient {
        val s = MiniServer { seen ->
            if (seen.path == "/api/me") Reply(200, """{"username":"a","csrf":"tok","pending_count":0}""".toByteArray()) else handler(seen)
        }.also { server = it }
        return ApiClient(Session("http://127.0.0.1:${s.port}", { "et_session=abc" }, allowInsecure = true))
    }

    private fun json(text: String) = Reply(200, text.toByteArray())

    @Test
    fun categoryTreeKeepsDirectionCountsColoursAndHidden() {
        val api = client {
            json(
                """{"palette":["#0072B2","#D55E00"],"groups":[
                   {"id":1,"name":"food","direction":"expense","hidden":false,"count":2,"color":"#0072B2","children":[]},
                   {"id":2,"name":"rent","direction":"expense","hidden":true,"count":1,"color":"#D55E00","children":[]}]}""",
            )
        }
        val data = api.categoryTree()
        assertEquals(listOf("#0072B2", "#D55E00"), data.palette)
        assertEquals("food", data.groups[0].name)
        assertEquals("#0072B2", data.groups[0].color)
        assertEquals("expense", data.groups[1].direction)
        assertTrue(data.groups[1].hidden)
        assertEquals(1, data.groups[1].count)
    }

    @Test
    fun entryDetailListsItsSourcesAndReference() {
        val api = client {
            json(
                """{"id":"e1","direction":"expense","amount_minor":24931,"occurred_on":"2026-11-09","counterparty":"Shop","category":"food",
                   "category_suggested":false,"note":null,"status":"pending_review","source":null,"possible_duplicate":false,"offset":false,
                   "category_color":"#0072B2","ref":"016313162849APM04134","time":"16:28",
                   "sources":[{"label":"KBank Live (LINE)","kind":"created","at":"2026-11-09T09:30:00+00:00"},{"label":"Slip photo","kind":"matched","at":null}]}""",
            )
        }
        val d = api.entryDetail("e1")
        assertEquals("#0072B2", d.entry.categoryColor)
        assertEquals("016313162849APM04134", d.ref)
        assertEquals(listOf("KBank Live (LINE)", "Slip photo"), d.sources.map { it.label })
        assertNull(d.sources[1].at)
    }

    @Test
    fun rulesAndDevices() {
        val api = client { seen ->
            if (seen.path == "/api/recurring") {
                json(
                    """{"today":"2026-11-10","rules":[{"id":3,"direction":"expense","amount_minor":50000,"counterparty":"Rent","category":null,
                    "note":null,"frequency":"monthly","start_date":"2026-11-01","end_date":null,"auto_confirm":false,"active":true,"next":"2026-12-01"}]}""",
                )
            } else {
                json("""{"apps":[{"package":"com.example.bank","label":null}],"albums":["Screenshots"],"disabled":"Receipt reading is not switched on yet."}""")
            }
        }
        val r = api.rules()
        assertEquals("2026-11-10", r.today)
        assertEquals(50000L, r.rules[0].amountMinor)
        assertNull(r.rules[0].category)
        assertEquals("2026-12-01", r.rules[0].next)
        val d = api.devices()
        assertEquals("com.example.bank", d.apps[0].packageName)
        assertNull(d.apps[0].label)
        assertEquals(listOf("Screenshots"), d.albums)
        assertTrue(d.disabled!!.contains("not switched on"))
    }

    @Test
    fun importUploadIsMultipartWithTheFilenameAndPassword() {
        val api = client { json("""{"batch_id":"b1"}""") }
        assertEquals("b1", api.uploadImport("statement.csv", "a,b\n1,2\n".toByteArray(), "secret"))
        val seen = server!!.requests.last()
        assertEquals("/api/imports", seen.path)
        assertEquals("tok", seen.headers["x-csrf"])
        assertTrue(seen.contentType!!.startsWith("multipart/form-data; boundary="))
        assertTrue(seen.body.contains("filename=\"statement.csv\""))
        assertTrue(seen.body.contains("name=\"password\""))
        assertTrue(seen.body.contains("secret"))
        assertTrue(seen.body.contains("a,b"))
    }

    @Test
    fun mappingViewAndRunUseTheServersColumnNumbers() {
        val api = client { seen ->
            if (seen.method == "GET") {
                json(
                    """{"status":"mapping","filename":"s.csv","columns":[{"index":0,"label":"Column 1: Date"},{"index":1,"label":"Column 2: Amount"}],
                    "preview":[["Date","Amount"],["05/11/2026","-120.00"]],"total_rows":1,
                    "mapping":{"has_header":true,"date_col":0,"description_col":null,"ref_col":null,"amount_mode":"signed","amount_col":1,
                    "debit_col":null,"credit_col":null,"negative_is_expense":true,"date_order":"auto"},"presets":[{"id":7,"name":"My bank"}]}""",
                )
            } else {
                json("""{"result":{"created":1,"flagged":0,"duplicates":0,"skipped":0,"left_out":0,"offset":0,"skipped_examples":[]}}""")
            }
        }
        val view = api.importView("b1") as ImportView.Mapping
        assertEquals(2, view.value.columns.size)
        assertEquals(1, view.value.mapping.amountCol)
        assertNull(view.value.mapping.descriptionCol)
        assertEquals("My bank", view.value.presets[0].name)
        assertEquals("Amount", view.value.preview[0][1])

        val result = api.runImport("b1", view.value.mapping.copy(descriptionCol = 1), "My bank")
        assertEquals(1, result.created)
        val sent = JSONObject(server!!.requests.last().body)
        assertEquals(0, sent.getInt("date_col"))
        assertEquals(1, sent.getInt("description_col"))
        assertTrue(sent.isNull("ref_col"))
        assertEquals("My bank", sent.getString("preset_name"))
        assertTrue(sent.getBoolean("negative_is_expense"))
    }

    @Test
    fun finishedImportShowsCountsAndResult() {
        val api = client {
            json("""{"status":"done","filename":"s.csv","result":{"created":3,"flagged":1,"duplicates":2,"skipped":0,"left_out":0,"offset":0,"skipped_examples":[]},"counts":{"waiting":3,"clean":2}}""")
        }
        val done = (api.importView("b1") as ImportView.Done).value
        assertEquals(3, done.result.created)
        assertEquals(2, done.clean)
        assertEquals("done", done.status)
    }

    @Test
    fun receiptUploadAndReadingFillTheDraft() {
        val api = client { seen ->
            if (seen.method == "POST") json("""{"id":"r1"}""")
            else json("""{"id":"r1","values":{"direction":null,"amount":"245.00","occurred_on":"2026-11-10","counterparty":"Sample Cafe","category":"","note":"2 coffees"},"warnings":["Amount looks high"],"reason":"Card receipt.","has_image":true}""")
        }
        assertEquals("r1", api.uploadReceipt(byteArrayOf(1, 2, 3)))
        assertTrue(server!!.requests.last().body.contains("filename=\"receipt.jpg\""))
        val reading = api.receipt("r1")
        assertEquals("expense", reading.draft.direction)  // no direction found: the form starts on expense
        assertEquals("245.00", reading.draft.amount)
        assertEquals(listOf("Amount looks high"), reading.warnings)
        assertTrue(reading.hasImage)
    }

    @Test
    fun inboxReadingHasTheSubject() {
        val api = client {
            json("""{"id":"m1","subject":"Order shipped","sender_domain":"shop.example.com","received_at":"2026-11-10T05:00:00+00:00","values":{"direction":"income","amount":"","occurred_on":"2026-11-10","counterparty":"Shop","category":"","note":""},"warnings":[],"reason":""}""")
        }
        val reading = api.inbox("m1")
        assertEquals("Order shipped", reading.title)
        assertEquals("income", reading.draft.direction)
        assertFalse(reading.hasImage)
    }

    @Test
    fun columnMappingRoundTrips() {
        val m = ColumnMapping(dateCol = 2, amountCol = 5, negativeIsExpense = false, dateOrder = "dmy")
        val back = ColumnMapping.parse(JSONObject(m.toJson("").toString()))
        assertEquals(m, back)
    }
}
