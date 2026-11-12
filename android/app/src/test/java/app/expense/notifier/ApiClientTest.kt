package app.expense.notifier

import app.expense.notifier.api.ApiClient
import app.expense.notifier.api.ApiException
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

class ApiClientTest {
    private var server: MiniServer? = null
    private var cookie: String? = null
    private val stored = mutableListOf<String>()

    @After
    fun stop() {
        server?.stop()
    }

    private fun json(text: String) = text.toByteArray()

    private fun client(handler: (Seen) -> Reply): ApiClient {
        val s = MiniServer(handler).also { server = it }
        val session = Session("http://127.0.0.1:${s.port}", { cookie }, { headers -> stored += headers; cookie = "et_session=fresh" }, allowInsecure = true)
        return ApiClient(session)
    }

    @Test
    fun loginSendsJsonWithoutACookieAndKeepsTheSessionCookie() {
        val api = client { Reply(200, json("""{"username":"alice","csrf":"tok"}"""), setCookie = "et_session=abc; Path=/") }
        assertEquals("alice", api.login("alice", "pw"))
        val seen = server!!.requests.single()
        assertEquals("POST", seen.method)
        assertEquals("/api/login", seen.path)
        assertNull(seen.cookie)
        assertTrue(seen.contentType!!.startsWith("application/json"))
        val sent = JSONObject(seen.body)
        assertEquals("alice", sent.getString("username"))
        assertEquals("pw", sent.getString("password"))
        assertEquals(listOf("et_session=abc; Path=/"), stored)
    }

    @Test
    fun aWrongPasswordIsTheServersMessage() {
        val api = client { Reply(401, json("""{"detail":"Wrong username or password."}""")) }
        try {
            api.login("alice", "nope")
            fail("expected an ApiException")
        } catch (e: ApiException) {
            assertEquals(401, e.status)
            assertEquals("Wrong username or password.", e.message)
        }
    }

    @Test
    fun withoutACookieNothingIsSent() {
        val api = client { Reply(200, json("{}")) }
        try {
            api.me()
            fail("expected an ApiException")
        } catch (e: ApiException) {
            assertTrue(e.signedOut)
        }
        assertTrue(server!!.requests.isEmpty())
    }

    @Test
    fun meSendsTheCookieAndReadsTheAnswer() {
        cookie = "et_session=abc"
        val api = client { Reply(200, json("""{"username":"alice","csrf":"tok","pending_count":3}""")) }
        val me = api.me()
        assertEquals("alice", me.username)
        assertEquals(3, me.pendingCount)
        assertEquals("et_session=abc", server!!.requests.single().cookie)
    }

    @Test
    fun aSessionTheServerRefusesIsSignedOut() {
        cookie = "et_session=old"
        val api = client { Reply(401, json("""{"detail":"Not signed in."}""")) }
        try {
            api.me()
            fail("expected an ApiException")
        } catch (e: ApiException) {
            assertTrue(e.signedOut)
        }
    }

    @Test
    fun meCarriesTheTrackingModeAndItCanBeChanged() {
        cookie = "et_session=abc"
        val api = client { seen ->
            if (seen.path == "/api/me") Reply(200, json("""{"username":"alice","csrf":"tok-1","pending_count":2,"mode":"expense"}"""))
            else Reply(200, json("""{"mode":"both"}"""))
        }
        assertEquals("expense", api.me().mode)
        api.setMode("both")
        val change = server!!.requests.last()
        assertEquals("/api/mode", change.path)
        assertEquals("tok-1", change.headers["x-csrf"])
        assertEquals("both", org.json.JSONObject(change.body).getString("mode"))
    }

    @Test
    fun changesCarryTheTokenFromMe() {
        cookie = "et_session=abc"
        val api = client { seen ->
            if (seen.path == "/api/me") Reply(200, json("""{"username":"alice","csrf":"tok-1","pending_count":0}"""))
            else Reply(200, json("""{"ok":true}"""))
        }
        api.post("/api/review/confirm-all")
        val change = server!!.requests.last()
        assertEquals("POST", change.method)
        assertEquals("tok-1", change.headers["x-csrf"])
        assertEquals(listOf("/api/me", "/api/review/confirm-all"), server!!.requests.map { it.path })
    }

    @Test
    fun aRefusedTokenIsRefetchedOnceAndTheCallRetried() {
        cookie = "et_session=abc"
        var token = 0
        var refused = false
        val api = client { seen ->
            when {
                seen.path == "/api/me" -> Reply(200, json("""{"username":"alice","csrf":"tok-${++token}","pending_count":0}"""))
                !refused -> { refused = true; Reply(403, json("""{"detail":"Invalid CSRF token."}""")) }
                else -> Reply(200, json("""{"ok":true}"""))
            }
        }
        assertTrue(api.delete("/api/entries/1").getBoolean("ok"))
        assertEquals(listOf("tok-1", "tok-2"), server!!.requests.filter { it.path != "/api/me" }.map { it.headers["x-csrf"] })
    }

    @Test
    fun aValidationListGetsAPlainSentence() {
        cookie = "et_session=abc"
        val api = client { seen ->
            if (seen.path == "/api/me") Reply(200, json("""{"username":"a","csrf":"t","pending_count":0}"""))
            else Reply(422, json("""{"detail":[{"msg":"field required"}]}"""))
        }
        try {
            api.post("/api/entries", JSONObject())
            fail("expected an ApiException")
        } catch (e: ApiException) {
            assertEquals(422, e.status)
            assertFalse(e.message.isNullOrBlank())
            assertTrue(e.message!!.contains("422"))
        }
    }

    @Test
    fun anUnreachableServerIsStatusZero() {
        cookie = "et_session=abc"
        val session = Session("http://127.0.0.1:1", { cookie }, allowInsecure = true, timeoutMs = 500)
        try {
            ApiClient(session).me()
            fail("expected an ApiException")
        } catch (e: ApiException) {
            assertEquals(0, e.status)
            assertFalse(e.signedOut)
        }
    }

    @Test
    fun renewedCookiesAreHandedBack() {
        cookie = "et_session=abc"
        val api = client { Reply(200, json("""{"username":"alice","csrf":"t","pending_count":0}"""), setCookie = "et_session=renewed; Path=/") }
        api.me()
        assertEquals(listOf("et_session=renewed; Path=/"), stored)
    }
}
