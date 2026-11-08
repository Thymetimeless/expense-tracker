package app.expense.notifier

import java.net.URI

/** Decides where a link may open. Pure, so it is unit tested. */
object Nav {
    /** True when [url] is on the same scheme, host and port as the tracker, so it may load inside the app. */
    fun sameOrigin(url: String, base: String): Boolean = try {
        val a = URI(url)
        val b = URI(base.trim().trimEnd('/'))
        a.scheme.equals(b.scheme, ignoreCase = true) && a.host.equals(b.host, ignoreCase = true) && port(a) == port(b)
    } catch (e: Exception) {
        false
    }

    private fun port(uri: URI): Int = if (uri.port != -1) uri.port else if (uri.scheme.equals("https", true)) 443 else 80

    /** The tracker's own sign-in page: the session ended, so the app signs in again with its token. */
    fun isLoginPage(url: String): Boolean = try {
        URI(url).path.trimEnd('/') == "/login"
    } catch (e: Exception) {
        false
    }

    fun isAppSettings(url: String): Boolean = url.startsWith("app://settings")

    fun enterUrl(base: String): String = base.trim().trimEnd('/') + "/app/enter"
}
