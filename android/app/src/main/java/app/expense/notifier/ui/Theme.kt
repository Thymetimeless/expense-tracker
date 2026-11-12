package app.expense.notifier.ui

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

/** The website's colours (`app/static/style.css`), so the native screens look like the pages they replace. */
object Tokens {
    val Bg = Color(0xFFF6F7F9)
    val Card = Color(0xFFFFFFFF)
    val Text = Color(0xFF0F172A)
    val Muted = Color(0xFF475569)
    val Line = Color(0xFFE2E8F0)
    val Soft = Color(0xFFEEF2F7)
    val Accent = Color(0xFF1D4ED8)
    val AccentSoft = Color(0xFFE8EEFC)
    val Bar = Color(0xFFBFD0F5)
    val In = Color(0xFF047857)
    val Out = Color(0xFFB91C1C)
    val Warn = Color(0xFF92400E)
    val WarnSoft = Color(0xFFFEF3C7)
}

@Composable
fun ExpenseTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = lightColorScheme(
            primary = Tokens.Accent,
            onPrimary = Color.White,
            primaryContainer = Tokens.AccentSoft,
            onPrimaryContainer = Tokens.Accent,
            background = Tokens.Bg,
            onBackground = Tokens.Text,
            surface = Tokens.Card,
            onSurface = Tokens.Text,
            surfaceVariant = Tokens.Soft,
            onSurfaceVariant = Tokens.Muted,
            outline = Tokens.Line,
            outlineVariant = Tokens.Line,
            error = Tokens.Out,
        ),
        content = content,
    )
}
