package app.expense.notifier

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.view.View
import android.view.WindowInsets
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView

/**
 * The tracker's web pages shown inside the app, signed in with the device token, so there is no browser and no
 * password. Every page and form of the website works here; links to other sites open in the phone's browser.
 */
class WebActivity : Activity() {
    private lateinit var prefs: Prefs
    private lateinit var web: WebView
    private lateinit var errorPanel: LinearLayout
    private lateinit var errorText: TextView
    private var chooser: ValueCallback<Array<Uri>>? = null
    private var lastSignIn = 0L

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        prefs = Prefs(this)
        if (!prefs.isConfigured) {
            startActivity(Intent(this, MainActivity::class.java))
            finish()
            return
        }

        web = WebView(this).apply {
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.allowFileAccess = false
            settings.userAgentString = settings.userAgentString + " ExpenseNotifier/" + Installer.installedVersionName(this@WebActivity)
            webViewClient = TrackerClient()
            webChromeClient = FileChooser()
        }
        errorText = TextView(this).apply { textSize = 16f; setPadding(48, 48, 48, 24) }
        errorPanel = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            visibility = View.GONE
            addView(errorText)
            addView(Button(context).apply { text = "Try again"; isAllCaps = false; setOnClickListener { signIn() } })
            addView(Button(context).apply {
                text = "App settings"; isAllCaps = false
                setOnClickListener { startActivity(Intent(this@WebActivity, MainActivity::class.java)) }
            })
        }
        val root = FrameLayout(this).apply {
            addView(web, FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT)
            addView(errorPanel, FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.WRAP_CONTENT)
            // Android 15 draws apps edge to edge: keep the page clear of the status bar, the gesture bar and the keyboard.
            setOnApplyWindowInsetsListener { view, insets ->
                if (Build.VERSION.SDK_INT >= 30) {
                    val bars = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.ime())
                    view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
                } else {
                    @Suppress("DEPRECATION")
                    view.setPadding(insets.systemWindowInsetLeft, insets.systemWindowInsetTop, insets.systemWindowInsetRight, insets.systemWindowInsetBottom)
                }
                insets
            }
        }
        setContentView(root)
        signIn()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        signIn()  // coming back from the settings screen: the address or token may have changed
    }

    /** Opens the tracker with the token in a header, never in the URL. The server answers with a session cookie. */
    private fun signIn() {
        lastSignIn = System.currentTimeMillis()
        errorPanel.visibility = View.GONE
        web.visibility = View.VISIBLE
        if (!prefs.isConfigured) {
            showError("The app is not set up yet.")
            return
        }
        web.loadUrl(Nav.enterUrl(prefs.serverUrl), mapOf("Authorization" to "Bearer ${prefs.token}"))
    }

    private fun showError(message: String) {
        errorText.text = message
        errorPanel.visibility = View.VISIBLE
        web.visibility = View.GONE
    }

    private inner class TrackerClient : WebViewClient() {
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            val url = request.url.toString()
            return when {
                Nav.isAppSettings(url) -> {
                    startActivity(Intent(this@WebActivity, MainActivity::class.java))
                    true
                }
                !Nav.sameOrigin(url, prefs.serverUrl) -> {
                    try {
                        startActivity(Intent(Intent.ACTION_VIEW, request.url))
                    } catch (e: ActivityNotFoundException) {
                        // nothing on the phone opens this kind of link
                    }
                    true
                }
                // The session ended: sign in again, but not in a loop if the server keeps sending us here.
                Nav.isLoginPage(url) && System.currentTimeMillis() - lastSignIn > 5_000 -> {
                    signIn()
                    true
                }
                else -> false
            }
        }

        override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
            if (request.isForMainFrame) showError("Could not reach the server (${error.description}). Is Tailscale on?")
        }

        override fun onReceivedHttpError(view: WebView, request: WebResourceRequest, response: WebResourceResponse) {
            if (request.isForMainFrame && response.statusCode == 401) {
                showError("The server refused this device's token. Create a new one on the Phone notifications page and paste it in App settings.")
            }
        }
    }

    private inner class FileChooser : WebChromeClient() {
        override fun onShowFileChooser(view: WebView, callback: ValueCallback<Array<Uri>>, params: FileChooserParams): Boolean {
            chooser?.onReceiveValue(null)
            chooser = callback
            return try {
                startActivityForResult(params.createIntent(), REQ_FILE)
                true
            } catch (e: ActivityNotFoundException) {
                chooser = null
                callback.onReceiveValue(null)
                false
            }
        }
    }

    @Deprecated("Deprecated in Java")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        if (requestCode == REQ_FILE) {
            chooser?.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(resultCode, data))
            chooser = null
        } else {
            @Suppress("DEPRECATION") super.onActivityResult(requestCode, resultCode, data)
        }
    }

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        if (::web.isInitialized && web.visibility == View.VISIBLE && web.canGoBack()) web.goBack()
        else @Suppress("DEPRECATION") super.onBackPressed()
    }

    override fun onResume() {
        super.onResume()
        if (::web.isInitialized) web.onResume()
    }

    override fun onPause() {
        if (::web.isInitialized) web.onPause()
        super.onPause()
    }

    override fun onDestroy() {
        if (::web.isInitialized) web.destroy()
        super.onDestroy()
    }

    private companion object {
        const val REQ_FILE = 1
    }
}
