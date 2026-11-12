package app.expense.notifier

import org.json.JSONObject

/** What the phone needs to know about one picture: which one, where it is and when it was added. */
data class PhotoInfo(val id: Long, val album: String, val addedSec: Long)

/**
 * Which pictures are sent to the tracker: every new picture in an album the user allowed, nothing else.
 * The tracker's reader decides whether a picture is a slip. Pure logic, unit tested.
 */
object PhotoFilter {
    const val BATCH_LIMIT = 30
    const val FIRST_RUN_DAYS = 7L
    /** The one-time "since the 1st of this month" scan may send many more pictures than a normal scan. */
    const val BACKFILL_LIMIT = 200

    /** Unix seconds of the start (00:00, Asia/Bangkok) of the month that contains [nowSec]. */
    fun monthStartSec(nowSec: Long): Long {
        val zone = java.time.ZoneId.of("Asia/Bangkok")
        return java.time.Instant.ofEpochSecond(nowSec).atZone(zone).toLocalDate().withDayOfMonth(1).atStartOfDay(zone).toEpochSecond()
    }

    fun accepts(photo: PhotoInfo, albums: Set<String>): Boolean = photo.album in albums

    /** Where to start looking: after the last scan, or on the very first run a week back. */
    fun sinceSec(lastScanSec: Long, nowSec: Long): Long =
        if (lastScanSec > 0) lastScanSec else nowSec - FIRST_RUN_DAYS * 86_400

    /** The pictures to send now: the newest [BATCH_LIMIT] that pass the filter, newest first. */
    fun pick(found: List<PhotoInfo>, albums: Set<String>, limit: Int = BATCH_LIMIT): List<PhotoInfo> =
        found.filter { accepts(it, albums) }.sortedByDescending { it.addedSec }.take(limit)

    /** Everything up to this time has been looked at (sent or ruled out), so the next scan starts after it. */
    fun nextMark(found: List<PhotoInfo>, previous: Long): Long =
        maxOf(previous, found.maxOfOrNull { it.addedSec } ?: previous)

    /** Shrink factor for decoding so the longest side ends near [target] pixels without loading the full picture. */
    fun sampleSize(width: Int, height: Int, target: Int): Int {
        var sample = 1
        while (maxOf(width, height) / (sample * 2) >= target) sample *= 2
        return sample
    }

    /** The longest side the tracker wants (its own limit is 1568 pixels). */
    const val SEND_SIDE = 1568
}

/** One picture waiting in the send queue. Only the id is kept: the picture is read from the gallery when it is sent. */
data class PhotoJob(val id: Long, val album: String, val addedSec: Long) {
    fun toJson(): String = JSONObject().put("id", id).put("album", album).put("added", addedSec).toString()

    companion object {
        fun parse(json: String): PhotoJob? = try {
            val o = JSONObject(json)
            PhotoJob(o.getLong("id"), o.getString("album"), o.getLong("added"))
        } catch (e: Exception) {
            null
        }
    }
}

/** Builds a multipart/form-data body by hand (no library needed for one file and two fields). */
object Multipart {
    fun build(boundary: String, fields: Map<String, String>, name: String, filename: String, contentType: String, data: ByteArray): ByteArray {
        val out = java.io.ByteArrayOutputStream()
        fun text(value: String) = out.write(value.toByteArray(Charsets.UTF_8))
        for ((key, value) in fields) {
            text("--$boundary\r\nContent-Disposition: form-data; name=\"$key\"\r\n\r\n$value\r\n")
        }
        text("--$boundary\r\nContent-Disposition: form-data; name=\"$name\"; filename=\"$filename\"\r\nContent-Type: $contentType\r\n\r\n")
        out.write(data)
        text("\r\n--$boundary--\r\n")
        return out.toByteArray()
    }
}
