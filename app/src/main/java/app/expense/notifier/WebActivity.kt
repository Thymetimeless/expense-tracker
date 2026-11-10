package app.expense.notifier

import android.Manifest
import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.view.View
import android.view.WindowInsets
import android.webkit.CookieManager
import android.webkit.JavascriptInterface
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject

/**
 * The tracker shown inside the app. You sign in on the tracker's own login page with your user name and password;
 * the session cookie it sets is shared with the background work, so there is no token and no settings screen.
 * Links to other sites open in the phone's browser; file pickers are the system's own.
 */
class WebActivity : Activity() {
    private lateinit var web: WebView
    private lateinit var errorPanel: LinearLayout
    private lateinit var errorText: TextView
    private var chooser: ValueCallback<Array<Uri>>? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        CookieManager.getInstance().setAcceptCookie(true)

        web = WebView(this).apply {
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.allowFileAccess = false
            addJavascriptInterface(AppBridge(), "ExpenseApp")
            webViewClient = TrackerClient()
            webChromeClient = FileChooser()
        }
        errorText = TextView(this).apply { textSize = 16f; setPadding(48, 48, 48, 24) }
        errorPanel = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            visibility = View.GONE
            addView(errorText)
            addView(Button(context).apply { text = "Try again"; isAllCaps = false; setOnClickListener { load() } })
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

        // Notifications are how the app asks for anything, so ask for the permission to show them once.
        val prefs = Prefs(this)
        if (Build.VERSION.SDK_INT >= 33 && !prefs.askedNotificationPermission) {
            prefs.askedNotificationPermission = true
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 1)
        }
        MaintenanceWorker.schedule(this)
        load()
    }

    /** Asks once for access to pictures when albums are allowed on the tracker; after that a notification points to the settings. */
    private fun askForPhotos() {
        val prefs = Prefs(this)
        if (prefs.askedPhotoPermission || !PhotoSync.needsPermission(this)) return
        prefs.askedPhotoPermission = true
        val permission = if (Build.VERSION.SDK_INT >= 33) Manifest.permission.READ_MEDIA_IMAGES else Manifest.permission.READ_EXTERNAL_STORAGE
        requestPermissions(arrayOf(permission), REQ_PHOTOS)
    }

    @Deprecated("Deprecated in Java")
    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        @Suppress("DEPRECATION") super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == REQ_PHOTOS) {
            Setup.refresh(this)
            PhotoWorker.ensureWatching(this)
            PhotoWorker.scanNow(this)
        }
    }

    /** The page to open: the `path` the caller asked for (only a path on this site), else the home page. */
    private fun startPath(): String {
        val path = intent.getStringExtra(EXTRA_PATH).orEmpty()
        return if (path.startsWith("/") && !path.startsWith("//") && "\\" !in path) path else "/"
    }

    private fun load() {
        errorPanel.visibility = View.GONE
        web.visibility = View.VISIBLE
        web.loadUrl(BuildConfig.SERVER_URL.trimEnd('/') + startPath())
    }

    override fun onResume() {
        super.onResume()
        web.onResume()
        askForPhotos()
        Setup.refresh(this)
        if (Auth.cookie() != null) SendWorker.enqueue(this)  // anything queued while signed out goes now
    }

    private fun showError(message: String) {
        errorText.text = message
        errorPanel.visibility = View.VISIBLE
        web.visibility = View.GONE
    }

    private inner class TrackerClient : WebViewClient() {
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            if (Nav.sameOrigin(request.url.toString(), BuildConfig.SERVER_URL)) return false
            try {
                startActivity(Intent(Intent.ACTION_VIEW, request.url))
            } catch (e: ActivityNotFoundException) {
                // nothing on the phone opens this kind of link
            }
            return true
        }

        override fun onPageFinished(view: WebView, url: String) {
            CookieManager.getInstance().flush()  // so the background work sees a fresh sign-in
            if (Nav.refreshesState(url, BuildConfig.SERVER_URL) && Auth.cookie() != null) {
                Prefs(this@WebActivity).authFailed = false
                MaintenanceWorker.enqueueNow(this@WebActivity)
                SendWorker.enqueue(this@WebActivity)
            }
        }

        override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
            if (request.isForMainFrame) showError("Could not reach the server (${error.description}). Is Tailscale on?")
        }
    }

    /** Lets the tracker's Phone notifications page list this phone's apps. Only pages of the tracker are ever loaded here. */
    private inner class AppBridge {
        /** The phone's picture albums with their sizes, for the tracker's Photo albums list. Empty without access to pictures. */
        @JavascriptInterface
        fun photoAlbums(): String =
            JSONArray(Gallery.albums(this@WebActivity).map { JSONObject().put("name", it.first).put("count", it.second) }).toString()

        @JavascriptInterface
        fun installedApps(): String {
            val launcher = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
            val apps = packageManager.queryIntentActivities(launcher, 0)
                .map { it.loadLabel(packageManager).toString() to it.activityInfo.packageName }
                .filter { it.second != packageName }
                .distinctBy { it.second }
                .sortedBy { it.first.lowercase() }
            return JSONArray(apps.map { JSONObject().put("label", it.first).put("package", it.second) }).toString()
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
        if (web.visibility == View.VISIBLE && web.canGoBack()) web.goBack()
        else @Suppress("DEPRECATION") super.onBackPressed()
    }

    override fun onPause() {
        web.onPause()
        super.onPause()
    }

    override fun onDestroy() {
        web.destroy()
        super.onDestroy()
    }

    companion object {
        const val EXTRA_PATH = "path"
        private const val REQ_FILE = 1
        private const val REQ_PHOTOS = 2
    }
}
