package app.expense.notifier

import android.app.Activity
import android.content.Intent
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
import java.text.DateFormat
import java.util.Date

/** One screen: server address, token, which apps to forward, and the state of the queue. */
class MainActivity : Activity() {
    private lateinit var prefs: Prefs
    private lateinit var urlField: EditText
    private lateinit var tokenField: EditText
    private lateinit var statusView: TextView
    private lateinit var accessView: TextView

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

        setContentView(ScrollView(this).apply { addView(column) })
    }

    override fun onResume() {
        super.onResume()
        refresh()
    }

    private fun save() {
        val url = urlField.text.toString().trim()
        if (!url.startsWith("https://")) {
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
                when (val result = Sender(prefs.serverUrl, prefs.token).test()) {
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
