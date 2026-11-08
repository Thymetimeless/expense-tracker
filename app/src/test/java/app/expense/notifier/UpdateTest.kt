package app.expense.notifier

import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.io.File
import java.net.ServerSocket
import java.security.MessageDigest

private fun sha(bytes: ByteArray) = MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }


/** A tiny HTTP server on a plain socket (the JDK's own server is not visible to Android unit tests). */
private class MiniServer(private val handler: (path: String, authorization: String?) -> Pair<Int, ByteArray>) {
    private val socket = ServerSocket(0, 50, java.net.InetAddress.getByName("127.0.0.1"))
    val port: Int get() = socket.localPort
    private val thread = Thread {
        while (!socket.isClosed) {
            try {
                socket.accept().use { client ->
                    val input = client.getInputStream().bufferedReader(Charsets.ISO_8859_1)
                    val requestLine = input.readLine() ?: return@use
                    var authorization: String? = null
                    while (true) {
                        val line = input.readLine()
                        if (line.isNullOrEmpty()) break
                        if (line.startsWith("Authorization:", ignoreCase = true)) authorization = line.substringAfter(":").trim()
                    }
                    val (status, body) = handler(requestLine.split(" ")[1], authorization)
                    val head = "HTTP/1.1 $status X\r\nContent-Length: ${body.size}\r\nConnection: close\r\n\r\n"
                    client.getOutputStream().apply { write(head.toByteArray(Charsets.ISO_8859_1)); write(body); flush() }
                }
            } catch (e: java.io.IOException) {
                // the socket was closed or the client went away
            }
        }
    }.apply { isDaemon = true; start() }

    fun stop() = socket.close()
}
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
    private val seenAuth = ArrayList<String?>()

    @Before
    fun start() {
        tmp = File.createTempFile("upd", "dir").apply { delete(); mkdirs() }
        latestBody = info().toJson()
        server = MiniServer { path, authorization ->
            seenAuth.add(authorization)
            when (path) {
                "/api/app/latest" -> latestStatus to latestBody.toByteArray()
                "/api/app/download" -> downloadStatus to downloadBytes
                else -> 404 to ByteArray(0)
            }
        }
    }

    @After
    fun stop() {
        server.stop()
        tmp.deleteRecursively()
    }

    private fun info(code: Long = 2, bytes: ByteArray = apk) = UpdateInfo(code, "1.1", bytes.size.toLong(), sha(bytes), "notes")
    private fun client(token: String = "etn_t") = UpdateClient("http://127.0.0.1:${server.port}", token, allowInsecure = true, timeoutMs = 3000)

    @Test
    fun reportsANewerVersionAndSendsTheBearerToken() {
        val result = client().check(1)
        assertTrue(result is UpdateCheck.Available)
        assertEquals(2L, (result as UpdateCheck.Available).info.versionCode)
        assertEquals("Bearer etn_t", seenAuth.single())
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
    fun unreachableServerIsAFailureNotACrash() {
        val dead = UpdateClient("http://127.0.0.1:1", "t", allowInsecure = true, timeoutMs = 500)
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

    @Test
    fun requiresHttpsOutsideTests() {
        UpdateClient("https://example.com", "t")
        var refused = false
        try {
            UpdateClient("http://example.com", "t")
        } catch (e: IllegalArgumentException) {
            refused = true
        }
        assertTrue(refused)
    }
}

