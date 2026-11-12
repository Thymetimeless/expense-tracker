package app.expense.testtruemoney

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.material3.Button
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

private const val CHANNEL = "test_wallet"
private const val BAHT = "฿"

/**
 * Posts notifications in the shape of a TrueMoney payment notification ("You paid 19.00 to 7-Eleven. Your balance is
 * 111.75"), so the Expense app has something to read without a real payment. Nothing is sent anywhere by this app.
 */
class MainActivity : ComponentActivity() {
    private var counter = 0

    private fun post(amount: String, payee: String, balance: String) {
        val manager = getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(NotificationChannel(CHANNEL, "Test wallet", NotificationManager.IMPORTANCE_DEFAULT))
        val text = "You paid $BAHT $amount  to $payee. Your balance is $BAHT $balance"
        val note = Notification.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.ic_dialog_info).setContentTitle("Payment successful").setContentText(text).build()
        manager.notify(++counter + (System.currentTimeMillis() % 100000).toInt(), note)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 1)
        val ui = Handler(Looper.getMainLooper())
        setContent {
            MaterialTheme {
                var amount by remember { mutableStateOf("1.23") }
                var payee by remember { mutableStateOf("Test Shop") }
                var balance by remember { mutableStateOf("100.00") }
                var status by remember { mutableStateOf("") }
                Column(Modifier.fillMaxSize().statusBarsPadding().padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    Text("Test TrueMoney", style = MaterialTheme.typography.headlineSmall)
                    Text("Posts a TrueMoney-style payment notification for the Expense app to read. The time is when you press the button.")
                    OutlinedTextField(amount, { amount = it }, Modifier.fillMaxWidth(), label = { Text("Amount (Baht)") }, singleLine = true)
                    OutlinedTextField(payee, { payee = it }, Modifier.fillMaxWidth(), label = { Text("Paid to") }, singleLine = true)
                    OutlinedTextField(balance, { balance = it }, Modifier.fillMaxWidth(), label = { Text("Balance after (Baht)") }, singleLine = true)
                    Button({ post(amount, payee, balance); status = "Sent: $amount to $payee" }, Modifier.fillMaxWidth()) { Text("Send notification") }
                    OutlinedButton({
                        post(amount, payee, balance)
                        ui.postDelayed({ post(amount, payee, balance) }, 3000)
                        status = "Sent twice: $amount to $payee"
                    }, Modifier.fillMaxWidth()) { Text("Send twice (3 seconds apart)") }
                    if (status.isNotEmpty()) Text(status)
                }
            }
        }
    }
}
