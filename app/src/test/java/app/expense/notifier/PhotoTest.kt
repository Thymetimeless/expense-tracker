package app.expense.notifier

import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class PhotoFilterTest {
    private val albums = setOf("Screenshots")

    private fun photo(id: Long = 1, album: String = "Screenshots", added: Long = 1_000) = PhotoInfo(id, album, added)

    @Test
    fun onlyTheAlbumDecides() {
        assertTrue(PhotoFilter.accepts(photo(), albums))
        assertFalse(PhotoFilter.accepts(photo(album = "Camera"), albums))  // not an allowed album: never leaves the phone
        assertFalse(PhotoFilter.accepts(photo(), emptySet()))               // nothing allowed: nothing leaves
    }

    @Test
    fun firstRunLooksAWeekBackAndLaterRunsStartAfterTheMark() {
        val now = 2_000_000L
        assertEquals(now - 7 * 86_400, PhotoFilter.sinceSec(0, now))
        assertEquals(1_500_000L, PhotoFilter.sinceSec(1_500_000L, now))
    }

    @Test
    fun theMonthStartIsMidnightInBangkokOnTheFirst() {
        val zone = java.time.ZoneId.of("Asia/Bangkok")
        val first = java.time.ZonedDateTime.of(2026, 11, 1, 0, 0, 0, 0, zone).toEpochSecond()
        val now = java.time.ZonedDateTime.of(2026, 11, 13, 12, 30, 0, 0, zone).toEpochSecond()
        assertEquals(first, PhotoFilter.monthStartSec(now))
        assertEquals(first, PhotoFilter.monthStartSec(first))
    }

    @Test
    fun picksTheNewestThirtyOfTheAllowedAlbumsAndNothingElse() {
        val many = (1L..40L).map { photo(id = it, added = it) } + photo(id = 99, album = "Camera", added = 500)
        val picked = PhotoFilter.pick(many, albums)
        assertEquals(PhotoFilter.BATCH_LIMIT, picked.size)
        assertEquals(40, PhotoFilter.pick(many, albums, PhotoFilter.BACKFILL_LIMIT).size)  // the one-time scan is not cut at 30
        assertEquals(40L, picked.first().id)
        assertEquals(11L, picked.last().id)
        assertTrue(picked.none { it.album == "Camera" })
    }

    @Test
    fun theMarkOnlyMovesForwardAndCoversPicturesThatWereRuledOut() {
        assertEquals(50L, PhotoFilter.nextMark(listOf(photo(added = 50, album = "Camera"), photo(added = 20)), 10))
        assertEquals(10L, PhotoFilter.nextMark(emptyList(), 10))
        assertEquals(10L, PhotoFilter.nextMark(listOf(photo(added = 5)), 10))
    }

    @Test
    fun decodesBigPicturesSmallerWithoutLosingTooMuch() {
        assertEquals(1, PhotoFilter.sampleSize(1080, 2400, 1568))
        assertEquals(4, PhotoFilter.sampleSize(3000, 6400, 1568))  // 1600 px left, still above the target
        assertEquals(8, PhotoFilter.sampleSize(6000, 12800, 1568))
        assertEquals(1, PhotoFilter.sampleSize(100, 100, 1568))
    }
}

class PhotoJobTest {
    @Test
    fun roundTripsAndRejectsGarbage() {
        val job = PhotoJob(42, "Screenshots", 1794045600)
        assertEquals(job, PhotoJob.parse(job.toJson()))
        assertNull(PhotoJob.parse("nope"))
        assertNull(PhotoJob.parse("""{"id": 1}"""))
    }

    @Test
    fun keepsThaiAlbumNames() {
        val job = PhotoJob(1, "สลิปธนาคาร", 5)
        assertEquals("สลิปธนาคาร", PhotoJob.parse(job.toJson())!!.album)
    }
}

class MultipartTest {
    @Test
    fun buildsFieldsAndAFileWithTheBytesIntact() {
        val data = byteArrayOf(0, 1, 2, -1, -2, 13, 10, 45, 45)
        val body = Multipart.build("BND", mapOf("album" to "Screenshots", "taken_at" to "5"), "file", "slip.jpg", "image/jpeg", data)
        val text = body.toString(Charsets.ISO_8859_1)
        assertTrue(text.startsWith("--BND\r\nContent-Disposition: form-data; name=\"album\"\r\n\r\nScreenshots\r\n"))
        assertTrue(text.contains("name=\"taken_at\"\r\n\r\n5\r\n"))
        assertTrue(text.contains("name=\"file\"; filename=\"slip.jpg\"\r\nContent-Type: image/jpeg\r\n\r\n"))
        assertTrue(text.endsWith("\r\n--BND--\r\n"))
        val start = text.indexOf("image/jpeg\r\n\r\n") + "image/jpeg\r\n\r\n".length
        assertEquals(data.toList(), body.slice(start until start + data.size))
    }
}

class PhotoUploaderTest {
    private var cookie: String? = "et_session=abc"
    private var reply = Reply(200, """{"status":"created"}""".toByteArray(), setCookie = "et_session=renewed")
    private val renewed = ArrayList<String>()
    private val server = MiniServer { reply }

    @After
    fun stop() = server.stop()

    private fun uploader(port: Int = server.port) =
        PhotoUploader(Session("http://127.0.0.1:$port", { cookie }, { renewed.addAll(it) }, allowInsecure = true, timeoutMs = 2000))

    @Test
    fun postsTheMultipartBodyWithTheCookieAndTheAppHeader() {
        assertEquals(SendResult.Sent(200), uploader().post("JPEGDATA".toByteArray(), "Screenshots", 1794045600000))
        val seen = server.requests.single()
        assertEquals("POST", seen.method)
        assertEquals("/api/photos", seen.path)
        assertEquals("et_session=abc", seen.cookie)
        assertEquals("1", seen.appHeader)
        assertTrue(seen.contentType!!.startsWith("multipart/form-data; boundary="))
        assertTrue(seen.body.contains("JPEGDATA") && seen.body.contains("Screenshots") && seen.body.contains("1794045600000"))
        assertEquals(listOf("et_session=renewed"), renewed)
    }

    @Test
    fun answersMapToWhatTheQueueShouldDo() {
        reply = Reply(429)
        assertTrue(uploader().post(ByteArray(3), "A", 1) is SendResult.Retry)      // daily limit: keep it for tomorrow
        reply = Reply(502)
        assertTrue(uploader().post(ByteArray(3), "A", 1) is SendResult.Retry)      // the reader failed: try again
        reply = Reply(503)
        assertTrue(uploader().post(ByteArray(3), "A", 1) is SendResult.Retry)
        reply = Reply(422)
        assertTrue(uploader().post(ByteArray(3), "A", 1) is SendResult.Rejected)   // not a picture: never accepted
        reply = Reply(401)
        assertTrue(uploader().post(ByteArray(3), "A", 1) is SendResult.AuthFailed)
        assertTrue(uploader(port = 1).post(ByteArray(3), "A", 1) is SendResult.Retry)
    }

    @Test
    fun signedOutSendsNothing() {
        cookie = null
        assertEquals(SendResult.AuthFailed(401), uploader().post(ByteArray(3), "A", 1))
        assertTrue(server.requests.isEmpty())
    }
}

class AlbumListTest {
    @Test
    fun parsesTheAlbumListUnderItsOwnKey() {
        assertEquals(setOf("Screenshots", "สลิป"), AllowList.parse("""{"albums": ["Screenshots", "สลิป", ""]}""", "albums"))
        assertNull(AllowList.parse("""{"packages": []}""", "albums"))
    }
}
