package app.expense.notifier

import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.provider.Settings
import android.widget.Toast

/** Opened by the update notification. It has no screen: it asks for the install permission once, or starts the update. */
class UpdateActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (Installer.canInstall(this)) {
            Toast.makeText(this, "Downloading the update. Android will ask you to confirm.", Toast.LENGTH_LONG).show()
            InstallWorker.enqueue(this)
        } else {
            Toast.makeText(this, "Allow Expense Notifier to install updates, then tap the notification again.", Toast.LENGTH_LONG).show()
            startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:$packageName")))
        }
        finish()
    }
}
