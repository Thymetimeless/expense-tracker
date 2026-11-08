package app.expense.notifier

import android.content.Context
import android.content.SharedPreferences
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** Encrypts the device token with a key that never leaves the Android Keystore. */
object SecretStore {
    private const val ALIAS = "expense_notifier_token"

    private fun key(): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (store.getKey(ALIAS, null) as? SecretKey)?.let { return it }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        generator.init(
            KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build(),
        )
        return generator.generateKey()
    }

    fun encrypt(plain: String): String {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, key())
        val sealed = cipher.doFinal(plain.toByteArray(Charsets.UTF_8))
        return Base64.encodeToString(cipher.iv + sealed, Base64.NO_WRAP)
    }

    fun decrypt(encoded: String): String? = try {
        val raw = Base64.decode(encoded, Base64.NO_WRAP)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, raw.copyOfRange(0, 12)))
        String(cipher.doFinal(raw.copyOfRange(12, raw.size)), Charsets.UTF_8)
    } catch (e: Exception) {
        null
    }
}

class Prefs(context: Context) {
    private val prefs: SharedPreferences = context.applicationContext.getSharedPreferences("settings", Context.MODE_PRIVATE)

    var serverUrl: String
        get() = prefs.getString("server_url", DEFAULT_URL) ?: DEFAULT_URL
        set(value) = prefs.edit().putString("server_url", value.trim()).apply()

    var token: String
        get() = prefs.getString("token", null)?.let { SecretStore.decrypt(it) }.orEmpty()
        set(value) = prefs.edit().putString("token", if (value.isBlank()) null else SecretStore.encrypt(value.trim())).apply()

    var allowedPackages: Set<String>
        get() = prefs.getStringSet("allowed", emptySet()) ?: emptySet()
        set(value) = prefs.edit().putStringSet("allowed", HashSet(value)).apply()

    /** Plain http is only ever allowed in debug builds, so the emulator can reach a test server on this PC. */
    val allowInsecure: Boolean get() = BuildConfig.DEBUG

    fun isAcceptableUrl(url: String): Boolean = url.startsWith("https://") || (allowInsecure && url.startsWith("http://"))

    val isConfigured: Boolean get() = isAcceptableUrl(serverUrl) && token.isNotBlank()

    var sentCount: Int
        get() = prefs.getInt("sent", 0)
        set(value) = prefs.edit().putInt("sent", value).apply()

    var lastStatus: String
        get() = prefs.getString("last_status", "") ?: ""
        private set(value) = prefs.edit().putString("last_status", value).apply()

    var lastStatusAt: Long
        get() = prefs.getLong("last_status_at", 0)
        private set(value) = prefs.edit().putLong("last_status_at", value).apply()

    /** The newer release the server offered at the last check, or null when the app is up to date. */
    var availableUpdate: UpdateInfo?
        get() = UpdateInfo.parse(prefs.getString("update_info", null))
        set(value) = prefs.edit().putString("update_info", value?.toJson()).apply()

    /** The highest version we already notified the user about, so a version is announced once. */
    var notifiedVersion: Long
        get() = prefs.getLong("notified_version", 0)
        set(value) = prefs.edit().putLong("notified_version", value).apply()

    var askedNotificationPermission: Boolean
        get() = prefs.getBoolean("asked_notifications", false)
        set(value) = prefs.edit().putBoolean("asked_notifications", value).apply()

    fun recordStatus(message: String) {
        lastStatus = message
        lastStatusAt = System.currentTimeMillis()
    }

    companion object {
        const val DEFAULT_URL = "https://thyme.example.ts.net"
    }
}
