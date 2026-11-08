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

    /** Pages where the phone should refresh what it knows: the home page after signing in, and the apps page after editing it. */
    fun refreshesState(url: String, base: String): Boolean = try {
        sameOrigin(url, base) && URI(url).path.let { it.isNullOrEmpty() || it == "/" || it.startsWith("/devices") }
    } catch (e: Exception) {
        false
    }
}
