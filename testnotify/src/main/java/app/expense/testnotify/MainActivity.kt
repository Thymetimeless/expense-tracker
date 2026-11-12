package app.expense.testnotify

import android.Manifest
import androidx.activity.ComponentActivity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.material3.Button
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone

private const val CHANNEL = "test_bank"

/**
 * Posts notifications in the shape of a K PLUS notification, so the Expense app has something to read without a
 * real payment. Amounts default to 1.23 so test entries stand out in Review. Nothing is sent anywhere by this app.
 */
class MainActivity : ComponentActivity() {
    private var counter = 0

    private fun stamp(): String =
        SimpleDateFormat("d MMM yy h:mm a", Locale.ENGLISH).apply { timeZone = TimeZone.getTimeZone("Asia/Bangkok") }.format(Date())

    private fun post(title: String, amount: String, account: String, whenText: String) {
        val manager = getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(NotificationChannel(CHANNEL, "Test bank", NotificationManager.IMPORTANCE_DEFAULT))
        val text = "Account No. xxx-x-x$account-x Amount $amount Baht Date $whenText"
        val note = Notification.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.ic_dialog_info).setContentTitle(title).setContentText(text).build()
        manager.notify(++counter + (System.currentTimeMillis() % 100000).toInt(), note)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 1)
        val ui = Handler(Looper.getMainLooper())
        setContent {
            MaterialTheme {
                var deposit by remember { mutableStateOf(false) }
                var amount by remember { mutableStateOf("1.23") }
                var whenText by remember { mutableStateOf(stamp()) }
                var account by remember { mutableStateOf("1234") }
                var status by remember { mutableStateOf("") }
                val title = if (deposit) "Deposit" else "Transfer/Withdrawal"
                Column(Modifier.fillMaxSize().statusBarsPadding().padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    Text("Test notifier", style = MaterialTheme.typography.headlineSmall)
                    Text("Posts a K PLUS-style notification for the Expense app to read.")
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        FilterChip(!deposit, { deposit = false }, { Text("Payment") })
                        FilterChip(deposit, { deposit = true }, { Text("Deposit") })
                    }
                    OutlinedTextField(amount, { amount = it }, Modifier.fillMaxWidth(), label = { Text("Amount (Baht)") }, singleLine = true)
                    OutlinedTextField(whenText, { whenText = it }, Modifier.fillMaxWidth(), label = { Text("Date and time, like 12 Nov 26 9:05 PM") }, singleLine = true)
                    OutlinedTextField(account, { account = it }, Modifier.fillMaxWidth(), label = { Text("Account digits") }, singleLine = true)
                    Button({ post(title, amount, account, whenText); status = "Sent: $title $amount" }, Modifier.fillMaxWidth()) { Text("Send notification") }
                    OutlinedButton({
                        post(title, amount, account, whenText)
                        ui.postDelayed({ post(title, amount, account, whenText) }, 3000)
                        status = "Sent twice: $title $amount"
                    }, Modifier.fillMaxWidth()) { Text("Send twice (3 seconds apart)") }
                    OutlinedButton({ whenText = stamp() }, Modifier.fillMaxWidth()) { Text("Set time to now") }
                    if (status.isNotEmpty()) Text(status)
                }
            }
        }
    }
}
