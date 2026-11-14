package app.expense.notifier

import app.expense.notifier.ui.Format
import org.junit.Assert.assertEquals
import org.junit.Test

class FormatTest {
    @Test
    fun moneyHasThousandsSeparatorsAndTwoDecimals() {
        assertEquals("0.00", Format.minor(0))
        assertEquals("0.99", Format.minor(99))
        assertEquals("12,345.67", Format.minor(1234567))
        assertEquals("45,000.00", Format.minor(4500000))
        assertEquals("-2.05", Format.minor(-205))
    }

    @Test
    fun plainAmountsFillAFormField() {
        assertEquals("245.50", Format.plain(24550))
        assertEquals("0.05", Format.plain(5))
        assertEquals("12345.67", Format.plain(1234567))
    }

    @Test
    fun signedAmountsFollowTheDirection() {
        assertEquals("-250.00", Format.signed("expense", 25000))
        assertEquals("+1,200.00", Format.signed("income", 120000))
    }

    @Test
    fun monthsAndDays() {
        assertEquals("Nov 2026", Format.monthLabel("2026-11"))
        assertEquals("Oct", Format.monthLabel("2026-10", short = true))
        assertEquals("Today", Format.shortDay("2026-11-10", "2026-11-10"))
        assertEquals("Nov 9", Format.shortDay("2026-11-09", "2026-11-10"))
    }

    @Test
    fun dayHeadings() {
        assertEquals("9 Nov 26", Format.dayHeader("2026-11-09"))
        assertEquals("November 2026", Format.longMonth("2026-11"))
        assertEquals(listOf("2026-11", "2026-09"), Format.periodMonths(listOf("2026-11", "2026-09"), "2026-09"))
        assertEquals(listOf("2026-11", "2026-10", "2026-09"), Format.periodMonths(listOf("2026-11", "2026-09"), "2026-10"))
    }

    @Test
    fun namesGetACapitalFirstLetterOnly() {
        assertEquals("Food", Format.capFirst("food"))
        assertEquals("McDonald's", Format.capFirst("McDonald's"))
        assertEquals("", Format.capFirst(null))
    }

    @Test
    fun avatarLetterSkipsThaiLeadingVowelsAndMarks() {
        assertEquals("C", Format.initial("cafe"))
        assertEquals("ซ", Format.initial("เซเว่น"))
        assertEquals("ฟ", Format.initial("ฟู่หยวน89"))
        assertEquals("?", Format.initial(null))
        assertEquals("?", Format.initial(""))
    }

    @Test
    fun cardPaymentLabelIsSplitFromTheRestOfTheNote() {
        assertEquals(true, Format.isCardPayment("Card payment"))
        assertEquals(true, Format.isCardPayment("Card payment - Saver Bike ride"))
        assertEquals(false, Format.isCardPayment("Lunch"))
        assertEquals(null, Format.noteWithoutCardLabel("Card payment"))
        assertEquals("Saver Bike ride", Format.noteWithoutCardLabel("Card payment - Saver Bike ride"))
        assertEquals("Lunch", Format.noteWithoutCardLabel("Lunch"))
        assertEquals(null, Format.noteWithoutCardLabel(" "))
        assertEquals(null, Format.noteWithoutCardLabel(null))
    }

    @Test
    fun thePaymentLabelComesFromTheReceiptOrTheBankCheck() {
        assertEquals("Cash", Format.paymentLabel("cash", "card"))  // what the receipt prints wins
        assertEquals("Card payment", Format.paymentLabel(null, "card"))
        assertEquals("Transfer", Format.paymentLabel("qr", null))  // scan-to-pay is a transfer
        assertEquals("Transfer", Format.paymentLabel("transfer", "card"))
        assertEquals("Transfer", Format.paymentLabel(null, "transfer"))  // a bank mail or a slip proved it
        assertEquals(null, Format.paymentLabel(null, "waiting"))
    }

    @Test
    fun aRideNoteSplitsIntoTypeAndRoute() {
        assertEquals(Triple("Saver Bike", "Home Apartment", "Faculty Of Engineering - Chula"), Format.ride("Saver Bike: Home Apartment to Faculty Of Engineering - Chula"))
        assertEquals(null, Format.ride("2 coffees"))
        assertEquals(null, Format.ride(null))
    }

    @Test
    fun anEntryWithoutAPayeeIsNamedForWhatItIs() {
        assertEquals("Grab", Format.payeeName("Grab", "card"))
        assertEquals("Card payment", Format.payeeName(null, "card"))
        assertEquals("Unknown payee", Format.payeeName(null, "waiting"))
        assertEquals("Unknown payee", Format.payeeName(null, null))
        assertEquals("Card payment", Format.payeeName(null, null, "card"))  // the owner or the receipt says card
        assertEquals("Unknown payee", Format.payeeName(null, "card", "cash"))  // the owner's pick wins over the bank check
    }

    @Test
    fun theDayLineAddsTheExactTimeWhenThereIsOne() {
        assertEquals("Nov 5 12:20", Format.dayAndTime("2026-11-05", "2026-11-12", "12:20"))
        assertEquals("Nov 5", Format.dayAndTime("2026-11-05", "2026-11-12", null))
        assertEquals("12:20", Format.dayAndTime("2026-11-05", "2026-11-12", "12:20", day = false))
        assertEquals("", Format.dayAndTime("2026-11-05", "2026-11-12", null, day = false))
    }
}
