package app.expense.notifier

import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PayloadTest {
    @Test
    fun buildsTheBodyTheServerExpects() {
        val json = JSONObject(Payload.build("com.example.bank", "Payment", "You paid 245.00", 1794045600000, "k1"))
        assertEquals("com.example.bank", json.getString("package"))
        assertEquals("Payment", json.getString("title"))
        assertEquals("You paid 245.00", json.getString("text"))
        assertEquals(1794045600000, json.getLong("posted_at"))
        assertEquals("k1|1794045600000", json.getString("key"))
    }

    @Test
    fun trimsAndLimitsLengthsAndOmitsEmptyKey() {
        val json = JSONObject(Payload.build("a.b", "  t  ", "x".repeat(5000), 1L, null))
        assertEquals("t", json.getString("title"))
        assertEquals(Payload.MAX_TEXT, json.getString("text").length)
        assertFalse(json.has("key"))
        assertFalse(JSONObject(Payload.build("a.b", null, null, 1L, " ")).has("key"))
    }

    @Test
    fun keepsThaiAndQuotesIntact() {
        val json = JSONObject(Payload.build("a.b", "โอนเงิน", "He said \"hi\" \\ 100.50", 1L, null))
        assertEquals("โอนเงิน", json.getString("title"))
        assertEquals("He said \"hi\" \\ 100.50", json.getString("text"))
    }

    @Test
    fun picksTheFullestText() {
        assertEquals("big", Payload.pickText("short", "big", arrayOf("l1")))
        assertEquals("l1\nl2", Payload.pickText("short", null, arrayOf("l1", " l2 ")))
        assertEquals("short", Payload.pickText("short", " ", null))
        assertEquals("", Payload.pickText(null, null, null))
    }
}

class SenderTest {
    private var cookie: String? = "et_session=abc"
    private val renewed = ArrayList<String>()
    private var reply = Reply(202, "{}".toByteArray(), setCookie = "et_session=renewed")
    private val server = MiniServer { reply }

    @After
    fun stop() = server.stop()

    private fun sender(port: Int = server.port) =
        Sender(Session("http://127.0.0.1:$port", { cookie }, { renewed.addAll(it) }, allowInsecure = true, timeoutMs = 2000))

    @Test
    fun classifiesStatusCodes() {
        assertTrue(Sender.classify(202) is SendResult.Sent)
        assertTrue(Sender.classify(200) is SendResult.Sent)
        assertTrue(Sender.classify(401) is SendResult.AuthFailed)
        assertTrue(Sender.classify(403) is SendResult.AuthFailed)
        assertTrue(Sender.classify(503) is SendResult.Retry)
        assertTrue(Sender.classify(500) is SendResult.Retry)
        assertTrue(Sender.classify(429) is SendResult.Retry)
        assertTrue(Sender.classify(302) is SendResult.Retry)
        assertTrue(Sender.classify(422) is SendResult.Rejected)
        assertTrue(Sender.classify(413) is SendResult.Rejected)
    }

    @Test
    fun postsJsonWithTheSessionCookie() {
        assertEquals(SendResult.Sent(202), sender().post("""{"package":"a.b","text":"x"}"""))
        val seen = server.requests.single()
        assertEquals("POST", seen.method)
        assertEquals("/api/notifications", seen.path)
        assertEquals("et_session=abc", seen.cookie)
        assertTrue(seen.contentType!!.startsWith("application/json"))
        assertEquals("""{"package":"a.b","text":"x"}""", seen.body)
        assertEquals(listOf("et_session=renewed"), renewed)  // sending alone keeps the session alive
    }

    @Test
    fun nobodySignedInSendsNothingAndAsksForASignIn() {
        cookie = null
        assertEquals(SendResult.AuthFailed(401), sender().post("{}"))
        assertTrue(server.requests.isEmpty())
    }

    @Test
    fun aRefusedSessionIsAnAuthFailureAndDoesNotRenewTheCookie() {
        reply = Reply(401, "{}".toByteArray(), setCookie = "et_session=should-not-be-kept")
        assertEquals(SendResult.AuthFailed(401), sender().post("{}"))
        assertTrue(renewed.isEmpty())
    }

    @Test
    fun serverTroubleAndAnUnreachableServerAreRetried() {
        reply = Reply(503)
        assertTrue(sender().post("{}") is SendResult.Retry)
        assertTrue(sender(port = 1).post("{}") is SendResult.Retry)
    }
}

class SessionTest {
    @Test
    fun requiresHttpsOutsideDebugBuilds() {
        Session("https://example.com", { null })
        var refused = false
        try {
            Session("http://example.com", { null })
        } catch (e: IllegalArgumentException) {
            refused = true
        }
        assertTrue(refused)
        Session("http://127.0.0.1:1", { null }, allowInsecure = true)
    }
}

class DrainerTest {
    private class FakeStore(vararg payloads: String) : Store {
        val items = payloads.mapIndexed { index, text -> QueuedItem(index + 1L, text) }.toMutableList()
        override fun oldest(limit: Int) = items.take(limit)
        override fun remove(id: Long) { items.removeAll { it.id == id } }
        override fun count() = items.size
    }

    @Test
    fun sendsEverythingOldestFirst() {
        val store = FakeStore("a", "b", "c")
        val seen = ArrayList<String>()
        var sent = 0
        val outcome = Drainer(store, { seen.add(it); SendResult.Sent(202) }, { sent++ }).run()
        assertEquals(Drainer.Outcome.DONE, outcome)
        assertEquals(listOf("a", "b", "c"), seen)
        assertEquals(3, sent)
        assertEquals(0, store.count())
    }

    @Test
    fun stopsAtTheFirstTemporaryFailureAndKeepsTheRest() {
        val store = FakeStore("a", "b", "c")
        var calls = 0
        val outcome = Drainer(store, { calls++; if (calls == 2) SendResult.Retry("offline") else SendResult.Sent(202) }).run()
        assertEquals(Drainer.Outcome.RETRY, outcome)
        assertEquals(listOf("b", "c"), store.items.map { it.payload })
    }

    @Test
    fun keepsEverythingWhenTheTokenIsRefused() {
        val store = FakeStore("a", "b")
        val messages = ArrayList<String>()
        val outcome = Drainer(store, { SendResult.AuthFailed(401) }, onStatus = { messages.add(it) }).run()
        assertEquals(Drainer.Outcome.AUTH_FAILED, outcome)
        assertEquals(2, store.count())
        assertTrue(messages.single().contains("token"))
    }

    @Test
    fun dropsAnItemTheServerWillNeverAcceptAndContinues() {
        val store = FakeStore("bad", "good")
        val outcome = Drainer(store, { if (it == "bad") SendResult.Rejected(422, "bad payload") else SendResult.Sent(202) }).run()
        assertEquals(Drainer.Outcome.DONE, outcome)
        assertEquals(0, store.count())
    }

    @Test
    fun handlesMoreThanOneBatch() {
        val store = FakeStore(*Array(120) { "n$it" })
        var sent = 0
        Drainer(store, { SendResult.Sent(202) }, { sent++ }).run()
        assertEquals(120, sent)
    }
}
