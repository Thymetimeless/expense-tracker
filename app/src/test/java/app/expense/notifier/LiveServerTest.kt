package app.expense.notifier

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test

/**
 * Opt-in check against a real server. Set EXPENSE_LIVE_URL (for example http://127.0.0.1:8792),
 * EXPENSE_LIVE_TOKEN, and optionally EXPENSE_LIVE_PACKAGE (an app on the server's allow-list).
 */
class LiveServerTest {
    private val url = System.getenv("EXPENSE_LIVE_URL")
    private val token = System.getenv("EXPENSE_LIVE_TOKEN")
    private val pkg = System.getenv("EXPENSE_LIVE_PACKAGE")

    @Test
    fun theRealServerAcceptsTheTestPingAndRefusesABadToken() {
        assumeTrue(url != null && token != null)
        assertTrue(Sender(url!!, token!!, allowInsecure = true).test() is SendResult.Sent)
        assertTrue(Sender(url, "etn_wrong", allowInsecure = true).test() is SendResult.AuthFailed)
    }

    @Test
    fun anAllowedAppNotificationIsAccepted() {
        assumeTrue(url != null && token != null && pkg != null)
        val body = Payload.build(pkg!!, "Payment", "You paid 245.00 THB to Sample Cafe. Ref LIVE-0001", System.currentTimeMillis(), "live-test")
        val result = Sender(url!!, token!!, allowInsecure = true).post(body)
        assertEquals(SendResult.Sent(202), result)
    }
}
