package app.expense.notifier

import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class SetupTest {
    private fun needs(access: Boolean = true, battery: Boolean = true, signedIn: Boolean = true, update: Boolean = false) =
        Setup.needs(access, battery, signedIn, update)

    @Test
    fun nothingIsAskedWhenEverythingIsInOrder() {
        assertEquals(emptySet<Setup.Need>(), needs())
    }

    @Test
    fun eachMissingThingIsItsOwnNotification() {
        assertEquals(setOf(Setup.Need.NOTIFICATION_ACCESS), needs(access = false))
        assertEquals(setOf(Setup.Need.BATTERY), needs(battery = false))
        assertEquals(setOf(Setup.Need.SIGN_IN), needs(signedIn = false))
        assertEquals(setOf(Setup.Need.UPDATE), needs(update = true))
        assertEquals(
            setOf(Setup.Need.SIGN_IN, Setup.Need.NOTIFICATION_ACCESS, Setup.Need.BATTERY, Setup.Need.UPDATE),
            needs(access = false, battery = false, signedIn = false, update = true),
        )
    }

    @Test
    fun photoAccessIsAskedForOnlyWhenAlbumsAreAllowedAndAccessIsMissing() {
        assertEquals(setOf(Setup.Need.PHOTOS), Setup.needs(true, true, true, false, photosNeeded = true))
        assertEquals(emptySet<Setup.Need>(), Setup.needs(true, true, true, false, photosNeeded = false))
    }

    @Test
    fun aFailedUpdateStaysOpenUntilAnInstallSucceeds() {
        assertEquals(setOf(Setup.Need.UPDATE_FAILED), Setup.needs(true, true, true, false, updateFailed = true))
        assertEquals(emptySet<Setup.Need>(), Setup.needs(true, true, true, false, updateFailed = false))
    }

    @Test
    fun notificationIdsAreDistinct() {
        assertEquals(Setup.Need.entries.size, Setup.Need.entries.map { it.id }.toSet().size)
    }
}

class AllowListTest {
    private var reply = Reply(200, """{"packages": ["com.a.bank", "com.b.pay", ""]}""".toByteArray(), setCookie = "et_session=renewed")
    private val renewed = ArrayList<String>()
    private var cookie: String? = "et_session=abc"
    private val server = MiniServer { reply }

    @After
    fun stop() = server.stop()

    private fun session(port: Int = server.port) =
        Session("http://127.0.0.1:$port", { cookie }, { renewed.addAll(it) }, allowInsecure = true, timeoutMs = 2000)

    @Test
    fun parsesThePackageList() {
        assertEquals(setOf("com.a.bank"), AllowList.parse("""{"packages": ["com.a.bank"]}"""))
        assertEquals(emptySet<String>(), AllowList.parse("""{"packages": []}"""))
        assertNull(AllowList.parse(null))
        assertNull(AllowList.parse("nope"))
        assertNull(AllowList.parse("""{"apps": []}"""))
        assertNull(AllowList.parse("""{"packages": [1, {"a": 2}]}"""))
    }

    @Test
    fun fetchesTheListWithTheCookieAndKeepsTheSessionAlive() {
        assertEquals(AppsResult.Ok(setOf("com.a.bank", "com.b.pay")), AllowList.fetch(session()))
        assertEquals("et_session=abc", server.requests.single().cookie)
        assertEquals(listOf("et_session=renewed"), renewed)
    }

    @Test
    fun mapsSignedOutRefusedAndBrokenAnswers() {
        cookie = null
        assertEquals(AppsResult.AuthFailed, AllowList.fetch(session()))
        assertEquals(0, server.requests.size)
        cookie = "et_session=abc"
        reply = Reply(401)
        assertEquals(AppsResult.AuthFailed, AllowList.fetch(session()))
        reply = Reply(500)
        assertEquals(AppsResult.Failed("The server answered 500."), AllowList.fetch(session()))
        reply = Reply(200, "garbage".toByteArray())
        assertEquals(AppsResult.Failed("The server sent an unusable answer."), AllowList.fetch(session()))
        assert(AllowList.fetch(session(port = 1)) is AppsResult.Failed)
    }
}
