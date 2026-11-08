package app.expense.notifier

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.text.InputType
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import java.io.File
import java.text.DateFormat
import java.util.Date

/** One screen: server address, token, which apps to forward, and the state of the queue. */
class MainActivity : Activity() {
    private lateinit var prefs: Prefs
    private lateinit var urlField: EditText
    private lateinit var tokenField: EditText
    private lateinit var statusView: TextView
    private lateinit var accessView: TextView
    private lateinit var updateView: TextView
    private lateinit var installButton: Button

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        prefs = Prefs(this)

        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(16), dp(16), dp(32))
        }
        column.addView(text("Expense Notifier", 22f, bold = true))
        column.addView(text("Sends notifications from the apps you pick to your expense tracker over Tailscale. " +
            "Each one waits for your check in the tracker's Review page.", 14f))

        column.addView(button("Open the tracker") {
            startActivity(Intent(this, WebActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP))
        })

        accessView = text("", 14f).also { column.addView(it, topMargin(16)) }
        column.addView(button("Open notification access settings") {
            startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))
        })
        column.addView(text("If the switch is greyed out on Android 13 or newer: Settings, Apps, Expense Notifier, " +
            "the three-dot menu, Allow restricted settings.", 12f))

        column.addView(text("Server address", 14f, bold = true), topMargin(20))
        urlField = EditText(this).apply {
            setText(prefs.serverUrl)
            inputType = InputType.TYPE_TEXT_VARIATION_URI
            setSingleLine()
        }
        column.addView(urlField)

        column.addView(text("Device token", 14f, bold = true), topMargin(12))
        tokenField = EditText(this).apply {
            hint = if (prefs.token.isNotBlank()) "Saved. Type a new one to replace it." else "Paste the token from the tracker"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            setSingleLine()
        }
        column.addView(tokenField)
        column.addView(button("Save") { save() })
        column.addView(button("Test connection") { testConnection() })

        column.addView(text("Apps", 14f, bold = true), topMargin(20))
        column.addView(button("Choose apps to forward") { startActivity(Intent(this, AppPickerActivity::class.java)) })
        column.addView(text("Add the same apps on the tracker's Phone notifications page too, or the server ignores them.", 12f))

        column.addView(text("Status", 14f, bold = true), topMargin(20))
        statusView = text("", 14f).also { column.addView(it) }
        column.addView(button("Send waiting notifications now") { SendWorker.enqueue(this); refresh() })
        column.addView(button("Battery settings") {
            startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
        })
        column.addView(text("Set this app to Unrestricted battery use, or Samsung may stop it in the background.", 12f))

        column.addView(text("Updates", 14f, bold = true), topMargin(20))
        updateView = text("", 14f).also { column.addView(it) }
        installButton = button("Install update") { installUpdate() }.also {
            it.visibility = View.GONE
            column.addView(it)
        }
        column.addView(button("Check for updates") { checkForUpdate(manual = true) })

        setContentView(ScrollView(this).apply { addView(column) })

        UpdateWorker.schedule(this)
        if (Build.VERSION.SDK_INT >= 33 && !prefs.askedNotificationPermission) {
            prefs.askedNotificationPermission = true
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 1)
        }
    }

    override fun onResume() {
        super.onResume()
        File(cacheDir, APK_NAME).delete()  // a leftover download from an earlier install attempt
        refresh()
        checkForUpdate(manual = false)
    }

    private fun checkForUpdate(manual: Boolean) {
        if (!prefs.isConfigured) return
        Thread {
            val result = UpdateChecker.run(this, notify = false)
            runOnUiThread {
                refresh()
                if (manual) {
                    toast(
                        when (result) {
                            is UpdateCheck.Available -> "Version ${result.info.versionName} is available."
                            UpdateCheck.UpToDate -> "You have the latest version."
                            UpdateCheck.AuthFailed -> "The server refused the token."
                            is UpdateCheck.Failed -> "Could not check: ${result.reason}"
                            null -> "Set the address and token first."
                        },
                    )
                }
            }
        }.start()
    }

    private fun installUpdate() {
        val info = prefs.availableUpdate ?: return
        if (!Installer.canInstall(this)) {
            toast("Allow this app to install updates, then tap Install update again.", long = true)
            startActivity(
                Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:$packageName")),
            )
            return
        }
        installButton.isEnabled = false
        Thread {
            val file = File(cacheDir, APK_NAME)
            val client = try {
                UpdateClient(prefs.serverUrl, prefs.token, prefs.allowInsecure)
            } catch (e: IllegalArgumentException) {
                runOnUiThread { toast(e.message ?: "Bad address"); installButton.isEnabled = true }
                return@Thread
            }
            var lastShown = -1
            val result = client.download(info, file) { bytes ->
                val percent = (bytes * 100 / info.sizeBytes).toInt()
                if (percent != lastShown) {
                    lastShown = percent
                    runOnUiThread { updateView.text = "Downloading ${info.versionName}: $percent%" }
                }
            }
            runOnUiThread {
                when (result) {
                    is DownloadResult.Ok -> {
                        updateView.text = "Downloaded. Android will ask you to confirm the update."
                        try {
                            Installer.install(this, result.file)
                        } catch (e: Exception) {
                            toast("Could not start the install: ${e.message}", long = true)
                            installButton.isEnabled = true
                        }
                    }
                    is DownloadResult.Failed -> {
                        toast("Download failed: ${result.reason}", long = true)
                        installButton.isEnabled = true
                        refresh()
                    }
                }
            }
        }.start()
    }

    private fun save() {
        val url = urlField.text.toString().trim()
        if (!prefs.isAcceptableUrl(url)) {
            toast("The address must start with https://")
            return
        }
        prefs.serverUrl = url
        val token = tokenField.text.toString().trim()
        if (token.isNotEmpty()) {
            prefs.token = token
            tokenField.setText("")
            tokenField.hint = "Saved. Type a new one to replace it."
        }
        SendWorker.enqueue(this)
        toast("Saved")
        refresh()
    }

    private fun testConnection() {
        save()
        if (!prefs.isConfigured) {
            toast("Enter the address and token first")
            return
        }
        toast("Testing...")
        Thread {
            val message = try {
                when (val result = Sender(prefs.serverUrl, prefs.token, prefs.allowInsecure).test()) {
                    is SendResult.Sent -> "Connected. The token works."
                    is SendResult.AuthFailed -> "The server refused the token (${result.status})."
                    is SendResult.Retry -> "Could not reach the server: ${result.reason}. Is Tailscale on?"
                    is SendResult.Rejected -> "The server answered ${result.status}."
                }
            } catch (e: IllegalArgumentException) {
                e.message ?: "Bad address"
            }
            runOnUiThread { toast(message, long = true); prefs.recordStatus(message); refresh() }
        }.start()
    }

    private fun refresh() {
        val enabled = Settings.Secure.getString(contentResolver, "enabled_notification_listeners")
            ?.contains(packageName) == true
        accessView.text = if (enabled) "Notification access: ON" else "Notification access: OFF. Turn it on below."
        val last = if (prefs.lastStatusAt > 0) {
            "${prefs.lastStatus} (${DateFormat.getTimeInstance(DateFormat.SHORT).format(Date(prefs.lastStatusAt))})"
        } else {
            "No activity yet"
        }
        statusView.text = "Forwarding ${prefs.allowedPackages.size} app(s)\n" +
            "Sent: ${prefs.sentCount}   Waiting: ${Queue(this).count()}\n" +
            "Last: $last"

        val installed = "Version ${Installer.installedVersionName(this)} (${Installer.installedVersionCode(this)})"
        val offered = prefs.availableUpdate?.takeIf { it.isNewerThan(Installer.installedVersionCode(this)) }
        if (offered != null) {
            val notes = if (offered.notes.isNotBlank()) "\n${offered.notes}" else ""
            updateView.text = "$installed\nUpdate ${offered.versionName} is available.$notes"
            installButton.visibility = View.VISIBLE
            installButton.isEnabled = true
        } else {
            updateView.text = "$installed\nUp to date."
            installButton.visibility = View.GONE
        }
    }

    private companion object {
        const val APK_NAME = "update.apk"
    }

    private fun toast(message: String, long: Boolean = false) =
        Toast.makeText(this, message, if (long) Toast.LENGTH_LONG else Toast.LENGTH_SHORT).show()

    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()

    private fun topMargin(dp: Int) = LinearLayout.LayoutParams(
        LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT,
    ).apply { topMargin = dp(dp) }

    private fun text(value: String, size: Float, bold: Boolean = false) = TextView(this).apply {
        text = value
        textSize = size
        if (bold) setTypeface(typeface, android.graphics.Typeface.BOLD)
        setPadding(0, dp(4), 0, dp(4))
    }

    private fun button(label: String, onClick: (View) -> Unit) = Button(this).apply {
        text = label
        isAllCaps = false
        setOnClickListener(onClick)
    }
}
