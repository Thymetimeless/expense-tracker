package app.expense.notifier

import android.webkit.CookieManager

/** The web view's signed-in cookie, shared with the background work through Android's cookie store. */
object Auth {
    private const val COOKIE_NAME = "et_session"

    /** The tracker's session cookie as a Cookie header value, or null when signed out or expired. */
    fun cookie(): String? = try {
        CookieManager.getInstance().getCookie(BuildConfig.SERVER_URL)
            ?.split(";")?.map { it.trim() }?.firstOrNull { it.startsWith("$COOKIE_NAME=") && it.length > COOKIE_NAME.length + 1 }
    } catch (e: Exception) {
        null  // no web view on this phone
    }

    fun remember(setCookieHeaders: List<String>) {
        val manager = CookieManager.getInstance()
        setCookieHeaders.forEach { manager.setCookie(BuildConfig.SERVER_URL, it) }
        manager.flush()
    }

    fun session(): Session = Session(BuildConfig.SERVER_URL, ::cookie, ::remember, allowInsecure = BuildConfig.DEBUG)
}
