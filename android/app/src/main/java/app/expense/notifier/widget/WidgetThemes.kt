package app.expense.notifier.widget

import android.content.Context
import android.os.Build

/**
 * One look for the widget. Colours are ARGB. [background] is null for the see-through themes; [alpha] (0-100) is how
 * solid the background is by default, and the user's slider overrides it.
 */
data class WidgetTheme(
    val key: String,
    val label: String,
    val background: Int?,
    val alpha: Int,
    val text: Int,
    val muted: Int,
    val reviewBg: Int,
    val reviewText: Int,
    val badge: Int,
    val badgeText: Int,
    val plus: Int,
    val plusIcon: Int,
    val day: Int,
    val today: Int,
    val picked: Int,
)

object WidgetThemes {
    private fun c(argb: Long) = argb.toInt()

    val all: List<WidgetTheme> = listOf(
        WidgetTheme("light", "Light", c(0xFFFFFFFF), 100, c(0xFF0F172A), c(0xFF475569), c(0xFFFEF3C7), c(0xFF92400E), c(0xFFD97706), c(0xFFFFFFFF), c(0xFF1D4ED8), c(0xFFFFFFFF), c(0xFFF1F5F9), c(0xFFDBEAFE), c(0xFFE2E8F0)),
        WidgetTheme("dark", "Dark", c(0xFF111827), 100, c(0xFFF8FAFC), c(0xFF94A3B8), c(0xFF422006), c(0xFFFDE68A), c(0xFFF59E0B), c(0xFF111827), c(0xFF3B82F6), c(0xFFFFFFFF), c(0xFF1F2937), c(0xFF1E3A8A), c(0xFF374151)),
        WidgetTheme("clear_white", "Transparent, white text", null, 0, c(0xFFFFFFFF), c(0xE0FFFFFF), c(0x38FFFFFF), c(0xFFFFFFFF), c(0xFFF59E0B), c(0xFF111827), c(0x40FFFFFF), c(0xFFFFFFFF), c(0x24FFFFFF), c(0x57FFFFFF), c(0x3DFFFFFF)),
        WidgetTheme("clear_dark", "Transparent, dark text", null, 0, c(0xFF0F172A), c(0xC70F172A), c(0x1A0F172A), c(0xFF0F172A), c(0xFFB45309), c(0xFFFFFFFF), c(0x1F0F172A), c(0xFF0F172A), c(0x120F172A), c(0x2B0F172A), c(0x210F172A)),
        WidgetTheme("half_white", "50% white", c(0xFFFFFFFF), 50, c(0xFF0F172A), c(0xFF334155), c(0xB3FFFFFF), c(0xFF92400E), c(0xFFD97706), c(0xFFFFFFFF), c(0xFF1D4ED8), c(0xFFFFFFFF), c(0x8CFFFFFF), c(0xF2DBEAFE), c(0xCCFFFFFF)),
        WidgetTheme("half_black", "50% black", c(0xFF000000), 45, c(0xFFFFFFFF), c(0xD1FFFFFF), c(0x2EFFFFFF), c(0xFFFDE68A), c(0xFFF59E0B), c(0xFF111827), c(0x38FFFFFF), c(0xFFFFFFFF), c(0x1AFFFFFF), c(0x47FFFFFF), c(0x33FFFFFF)),
        WidgetTheme("wallpaper", "Wallpaper colours", c(0xFFEADDFF), 100, c(0xFF21005D), c(0xFF4F378B), c(0xFFD0BCFF), c(0xFF21005D), c(0xFF6750A4), c(0xFFFFFFFF), c(0xFF6750A4), c(0xFFFFFFFF), c(0xFFF3EDF7), c(0xFFD0BCFF), c(0xFFE8DEF8)),
        WidgetTheme("bank_blue", "Bank blue", c(0xFF1D4ED8), 100, c(0xFFFFFFFF), c(0xD1FFFFFF), c(0xFFFBBF24), c(0xFF111827), c(0xFF111827), c(0xFFFBBF24), c(0x33FFFFFF), c(0xFFFFFFFF), c(0x1FFFFFFF), c(0x52FFFFFF), c(0x38FFFFFF)),
    )

    fun byKey(key: String?): WidgetTheme = all.firstOrNull { it.key == key } ?: all.first()

    /** [byKey], with "Wallpaper colours" taken from the phone's own palette (Android 12 and later). */
    fun resolve(context: Context, key: String?): WidgetTheme {
        val theme = byKey(key)
        if (theme.key != "wallpaper" || Build.VERSION.SDK_INT < 31) return theme
        fun sys(id: Int) = context.getColor(id)
        return theme.copy(
            background = sys(android.R.color.system_accent1_100),
            text = sys(android.R.color.system_accent1_900),
            muted = sys(android.R.color.system_accent1_700),
            reviewBg = sys(android.R.color.system_accent1_200),
            reviewText = sys(android.R.color.system_accent1_900),
            badge = sys(android.R.color.system_accent1_600),
            plus = sys(android.R.color.system_accent1_600),
            day = sys(android.R.color.system_accent1_50),
            today = sys(android.R.color.system_accent1_200),
            picked = sys(android.R.color.system_accent2_100),
        )
    }

    /** [argb] with its alpha replaced by [percent] (0-100). */
    fun withAlpha(argb: Int, percent: Int): Int = ((percent.coerceIn(0, 100) * 255 / 100) shl 24) or (argb and 0xFFFFFF)
}
