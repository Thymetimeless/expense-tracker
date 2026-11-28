package app.expense.notifier

import app.expense.notifier.widget.WidgetData
import app.expense.notifier.widget.WidgetFormat
import app.expense.notifier.widget.QrCrop
import app.expense.notifier.widget.WidgetLayout
import app.expense.notifier.widget.WidgetQr
import app.expense.notifier.widget.WidgetThemes
import app.expense.notifier.widget.freshPick
import app.expense.notifier.widget.layoutFor
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class WidgetTest {
    private val json = """
        {"today": "2026-11-21", "pending_count": 5, "days": [
          {"date": "2026-11-15", "total": 64200, "parts": [{"name": "food", "color": "#0072B2", "total": 64200}]},
          {"date": "2026-11-21", "total": 15550, "parts": [
            {"name": "food", "color": "#0072B2", "total": 10000},
            {"name": "No category", "color": "#94A3B8", "total": 5550}]}
        ]}
    """

    @Test
    fun parsesTheServerAnswer() {
        val data = WidgetData.parse(json)!!
        assertEquals(5, data.pendingCount)
        assertEquals("2026-11-21", data.days.last().date)
        assertEquals(0xFF94A3B8.toInt(), data.days.last().parts[1].color)
        assertEquals(15550L, data.days.last().total)
    }

    @Test
    fun brokenOrEmptyAnswersGiveNothing() {
        assertNull(WidgetData.parse(null))
        assertNull(WidgetData.parse("not json"))
        assertNull(WidgetData.parse("""{"today": "2026-11-21", "days": []}"""))
    }

    @Test
    fun aTappedDayIsShownUntilItLeavesTheWeek() {
        val data = WidgetData.parse(json)!!
        assertEquals("2026-11-15", data.shown("2026-11-15").date)
        assertEquals("2026-11-21", data.shown("2026-11-01").date)  // no longer among the 7 days: back to today
        assertEquals("2026-11-21", data.shown(null).date)
    }

    @Test
    fun amountsAndDays() {
        assertEquals("฿155", WidgetFormat.big(15500))
        assertEquals("฿155.50", WidgetFormat.big(15550))
        assertEquals("฿1,234", WidgetFormat.big(123400))
        assertEquals("642", WidgetFormat.tile(64200))
        assertEquals("156", WidgetFormat.tile(15550))
        assertEquals("1,234", WidgetFormat.tile(123400))
        assertEquals("12.3k", WidgetFormat.tile(1_234_500))
        assertEquals("Sat", WidgetFormat.dayName("2026-11-21"))
        assertEquals("Today · Sat 21 Nov", WidgetFormat.label("2026-11-21", "2026-11-21"))
        assertEquals("Sun 15 Nov", WidgetFormat.label("2026-11-15", "2026-11-21"))
    }

    @Test
    fun coloursAndAlpha() {
        assertEquals(0xFF0072B2.toInt(), WidgetData.hexColor("#0072B2"))
        assertEquals(0xFF64748B.toInt(), WidgetData.hexColor("red"))
        assertEquals(0x7FFFFFFF, WidgetThemes.withAlpha(0xFFFFFFFF.toInt(), 50))
        assertEquals(8, WidgetThemes.all.size)
    }

    @Test
    fun theLayoutFollowsTheWidgetSize() {
        assertEquals(WidgetLayout.QR_ONLY, layoutFor(150f, 150f, hasQr = true))  // 2x2
        assertEquals(WidgetLayout.TODAY_ONLY, layoutFor(150f, 150f, hasQr = false))
        assertEquals(WidgetLayout.SPENDING, layoutFor(300f, 150f, hasQr = true))  // 4x2
        assertEquals(WidgetLayout.QR_AND_SPENDING, layoutFor(300f, 240f, hasQr = true))  // 4x3
        assertEquals(WidgetLayout.SPENDING, layoutFor(300f, 240f, hasQr = false))
    }

    @Test
    fun theQrIsDecodedNoSmallerThanAsked() {
        assertEquals(1, WidgetQr.sampleSize(800, 800, 600))
        assertEquals(2, WidgetQr.sampleSize(1600, 1600, 600))
        assertEquals(4, WidgetQr.sampleSize(4000, 3000, 800))
    }

    @Test
    fun theQrSquareStaysInsideThePicture() {
        assertEquals(listOf(100, 200, 400), QrCrop(0.125f, 0.2f, 0.5f).toPixels(800, 1000).toList())
        assertEquals(listOf(0, 0, 800), QrCrop(-0.1f, -0.1f, 2f).toPixels(800, 1000).toList())  // too big: the whole width
        assertEquals(listOf(400, 600, 400), QrCrop(0.9f, 0.9f, 0.5f).toPixels(800, 1000).toList())  // pushed back inside
        assertEquals(QrCrop(0.1f, 0.2f, 0.3f), QrCrop.parse(QrCrop(0.1f, 0.2f, 0.3f).toString()))
        assertNull(QrCrop.parse("broken"))
    }

    @Test
    fun aTappedDayFallsBackToTodayAfterFiveMinutes() {
        val t = 1_000_000_000L
        assertEquals("2026-11-25", freshPick("2026-11-25", t, t + 4 * 60_000))
        assertNull(freshPick("2026-11-25", t, t + 5 * 60_000))
        assertNull(freshPick("2026-11-25", null, t))  // picked before this version: no time, so today
        assertNull(freshPick("", t, t))
    }
}
