package app.expense.notifier

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class NavTest {
    private val base = "https://thyme.example.ts.net"

    @Test
    fun onlyTheTrackerItselfLoadsInsideTheApp() {
        assertTrue(Nav.sameOrigin("https://thyme.example.ts.net/stats?month=2026-11", base))
        assertTrue(Nav.sameOrigin("https://THYME.example.ts.net:443/x", "$base/"))
        assertFalse(Nav.sameOrigin("https://evil.example.com/", base))
        assertFalse(Nav.sameOrigin("https://thyme.example.ts.net.evil.com/", base))
        assertFalse(Nav.sameOrigin("http://thyme.example.ts.net/", base))
        assertFalse(Nav.sameOrigin("https://thyme.example.ts.net:8443/", base))
        assertFalse(Nav.sameOrigin("mailto:a@b.c", base))
        assertFalse(Nav.sameOrigin("not a url", base))
        assertTrue(Nav.sameOrigin("http://10.0.2.2:8792/more", "http://10.0.2.2:8792"))
        assertFalse(Nav.sameOrigin("http://10.0.2.2:9999/more", "http://10.0.2.2:8792"))
    }

    @Test
    fun recognisesTheLoginPageAndTheSettingsLink() {
        assertTrue(Nav.isLoginPage("$base/login"))
        assertTrue(Nav.isLoginPage("$base/login/"))
        assertFalse(Nav.isLoginPage("$base/login-help"))
        assertFalse(Nav.isLoginPage("$base/"))
        assertTrue(Nav.isAppSettings("app://settings"))
        assertFalse(Nav.isAppSettings("https://example.com/app://settings"))
    }

    @Test
    fun buildsTheSignInAddress() {
        assertEquals("$base/app/enter", Nav.enterUrl(base))
        assertEquals("$base/app/enter", Nav.enterUrl("  $base/ "))
    }
}
