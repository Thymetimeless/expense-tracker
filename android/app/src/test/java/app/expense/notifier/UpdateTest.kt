package app.expense.notifier

import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.io.File
import java.security.MessageDigest

private fun sha(bytes: ByteArray) = MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }


class UpdateInfoTest {
    private val goodSha = "a".repeat(64)

    @Test
    fun parsesTheServersAnswer() {
        val info = UpdateInfo.parse("""{"version_code": 3, "version_name": "1.2", "size": 2048, "sha256": "$goodSha", "notes": "Fixes"}""")!!
        assertEquals(3, info.versionCode)
        assertEquals("1.2", info.versionName)
        assertEquals("Fixes", info.notes)
        assertEquals(info, UpdateInfo.parse(info.toJson()))
    }

    @Test
    fun rejectsAnythingImplausible() {
        assertNull(UpdateInfo.parse(null))
        assertNull(UpdateInfo.parse(""))
        assertNull(UpdateInfo.parse("not json"))
        assertNull(UpdateInfo.parse("""{"version_code": 3}"""))
        assertNull(UpdateInfo.parse("""{"version_code": 0, "version_name": "1", "size": 5, "sha256": "$goodSha"}"""))
        assertNull(UpdateInfo.parse("""{"version_code": 1, "version_name": " ", "size": 5, "sha256": "$goodSha"}"""))
        assertNull(UpdateInfo.parse("""{"version_code": 1, "version_name": "1", "size": 0, "sha256": "$goodSha"}"""))
        assertNull(UpdateInfo.parse("""{"version_code": 1, "version_name": "1", "size": ${UpdateInfo.MAX_SIZE + 1}, "sha256": "$goodSha"}"""))
        assertNull(UpdateInfo.parse("""{"version_code": 1, "version_name": "1", "size": 5, "sha256": "xyz"}"""))
    }

    @Test
    fun onlyAHigherVersionCodeIsNewer() {
        val info = UpdateInfo(5, "1.4", 10, goodSha, "")
        assertTrue(info.isNewerThan(4))
        assertFalse(info.isNewerThan(5))
        assertFalse(info.isNewerThan(6))
    }
}

class UpdateClientTest {
    private val apk = ByteArray(300_000) { (it % 251).toByte() }
    private lateinit var server: MiniServer
    private lateinit var tmp: File
    private var latestBody = ""
    private var latestStatus = 200
    private var downloadBytes = apk
    private var downloadStatus = 200
    private var signedIn = true
    private val renewed = ArrayList<String>()

    @Before
    fun start() {
        tmp = File.createTempFile("upd", "dir").apply { delete(); mkdirs() }
        latestBody = info().toJson()
        server = MiniServer { seen ->
            when (seen.path) {
                "/api/app/latest" -> Reply(latestStatus, latestBody.toByteArray(), setCookie = "et_session=renewed; Max-Age=2592000")
                "/api/app/download" -> Reply(downloadStatus, downloadBytes)
                else -> Reply(404)
            }
        }
    }

    @After
    fun stop() {
        server.stop()
        tmp.deleteRecursively()
    }

    private fun info(code: Long = 2, bytes: ByteArray = apk) = UpdateInfo(code, "1.1", bytes.size.toLong(), sha(bytes), "notes")

    private fun client(port: Int = server.port) = UpdateClient(
        Session("http://127.0.0.1:$port", { if (signedIn) "et_session=abc" else null }, { renewed.addAll(it) }, allowInsecure = true, timeoutMs = 3000),
    )

    @Test
    fun reportsANewerVersionAndSendsTheSessionCookie() {
        val result = client().check(1)
        assertTrue(result is UpdateCheck.Available)
        assertEquals(2L, (result as UpdateCheck.Available).info.versionCode)
        assertEquals("et_session=abc", server.requests.single().cookie)
        assertEquals(listOf("et_session=renewed; Max-Age=2592000"), renewed)  // the renewed cookie is passed on
    }

    @Test
    fun sameOrOlderServerVersionIsUpToDate() {
        assertEquals(UpdateCheck.UpToDate, client().check(2))
        assertEquals(UpdateCheck.UpToDate, client().check(9))
    }

    @Test
    fun mapsServerAnswers() {
        latestStatus = 404
        assertEquals(UpdateCheck.UpToDate, client().check(1))
        latestStatus = 401
        assertEquals(UpdateCheck.AuthFailed, client().check(1))
        latestStatus = 500
        assertTrue(client().check(1) is UpdateCheck.Failed)
        latestStatus = 200
        latestBody = "garbage"
        assertTrue(client().check(1) is UpdateCheck.Failed)
    }

    @Test
    fun nobodySignedInMeansNoRequestAtAll() {
        signedIn = false
        assertEquals(UpdateCheck.AuthFailed, client().check(1))
        assertTrue(client().download(info(), File(tmp, "a.apk")) is DownloadResult.Failed)
        assertTrue(server.requests.isEmpty())
    }

    @Test
    fun unreachableServerIsAFailureNotACrash() {
        val dead = client(port = 1)
        assertTrue(dead.check(1) is UpdateCheck.Failed)
        assertTrue(dead.download(info(), File(tmp, "a.apk")) is DownloadResult.Failed)
    }

    @Test
    fun downloadsAndVerifiesTheFile() {
        val target = File(tmp, "update.apk")
        var last = 0L
        val result = client().download(info(), target) { last = it }
        assertTrue(result is DownloadResult.Ok)
        assertEquals(apk.size.toLong(), last)
        assertEquals(sha(apk), sha256Hex(target))
        assertFalse(File(tmp, "update.apk.part").exists())
    }

    @Test
    fun refusesAFileWithTheWrongHash() {
        downloadBytes = apk.copyOf().also { it[10] = (it[10] + 1).toByte() }
        val target = File(tmp, "update.apk")
        val result = client().download(info(), target)
        assertTrue(result is DownloadResult.Failed)
        assertFalse(target.exists())
        assertFalse(File(tmp, "update.apk.part").exists())
    }

    @Test
    fun refusesATruncatedOrOversizedFile() {
        val target = File(tmp, "update.apk")
        downloadBytes = apk.copyOf(apk.size - 5)
        assertTrue(client().download(info(), target) is DownloadResult.Failed)
        downloadBytes = apk + byteArrayOf(1, 2, 3)
        assertTrue(client().download(info(), target) is DownloadResult.Failed)
        assertFalse(target.exists())
    }

    @Test
    fun aFailedDownloadKeepsAnExistingGoodFile() {
        val target = File(tmp, "update.apk").apply { writeText("old") }
        downloadStatus = 500
        assertTrue(client().download(info(), target) is DownloadResult.Failed)
        assertEquals("old", target.readText())
    }
}
