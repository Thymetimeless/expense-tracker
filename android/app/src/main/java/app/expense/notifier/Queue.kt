package app.expense.notifier

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper

data class QueuedItem(val id: Long, val payload: String)

/** Notifications waiting to be sent, so nothing is lost while the phone is offline or Tailscale is off. */
class Queue(context: Context, name: String = "queue.db") : SQLiteOpenHelper(context.applicationContext, name, null, 1), Store {
    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL("CREATE TABLE queue (id INTEGER PRIMARY KEY AUTOINCREMENT, payload TEXT NOT NULL, created_at INTEGER NOT NULL)")
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {}

    @Synchronized
    fun add(payload: String) {
        val db = writableDatabase
        val values = ContentValues().apply {
            put("payload", payload)
            put("created_at", System.currentTimeMillis())
        }
        db.insert("queue", null, values)
        // Keep the queue bounded: drop the oldest beyond MAX_ITEMS and anything older than MAX_AGE_MS.
        db.execSQL("DELETE FROM queue WHERE created_at < ?", arrayOf<Any>(System.currentTimeMillis() - MAX_AGE_MS))
        db.execSQL("DELETE FROM queue WHERE id NOT IN (SELECT id FROM queue ORDER BY id DESC LIMIT $MAX_ITEMS)")
    }

    @Synchronized
    override fun oldest(limit: Int): List<QueuedItem> {
        val items = ArrayList<QueuedItem>()
        readableDatabase.rawQuery("SELECT id, payload FROM queue ORDER BY id LIMIT ?", arrayOf(limit.toString())).use {
            while (it.moveToNext()) items.add(QueuedItem(it.getLong(0), it.getString(1)))
        }
        return items
    }

    @Synchronized
    override fun remove(id: Long) {
        writableDatabase.delete("queue", "id = ?", arrayOf(id.toString()))
    }

    @Synchronized
    override fun count(): Int =readableDatabase.rawQuery("SELECT COUNT(*) FROM queue", null).use { if (it.moveToFirst()) it.getInt(0) else 0 }

    companion object {
        const val MAX_ITEMS = 500
        const val MAX_AGE_MS = 3L * 24 * 60 * 60 * 1000
    }
}
