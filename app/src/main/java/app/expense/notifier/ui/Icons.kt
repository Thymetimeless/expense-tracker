package app.expense.notifier.ui

import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.size
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ColorFilter
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.addPathNodes
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp

/** The website's line icons (`base.html`'s `icon()` macro), 24x24, drawn with a 2 px round stroke. No icon library needed. */
enum class Ic(vararg val paths: String) {
    Home("M3 11l9-8 9 8", "M5 10v10h14V10"),
    Review("M3 12a9 9 0 1 0 18 0a9 9 0 1 0 -18 0", "M8 12.5l3 3 5-6"),
    Add("M12 5v14M5 12h14"),
    Stats("M5 20V10M12 20V4M19 20v-7"),
    Entries("M8 6h13M8 12h13M8 18h13", "M2.5 6a1 1 0 1 0 2 0a1 1 0 1 0 -2 0", "M2.5 12a1 1 0 1 0 2 0a1 1 0 1 0 -2 0", "M2.5 18a1 1 0 1 0 2 0a1 1 0 1 0 -2 0"),
    Receipt("M4 8h3l2-3h6l2 3h3v11H4z", "M8.5 13a3.5 3.5 0 1 0 7 0a3.5 3.5 0 1 0 -7 0"),
    Import("M12 4v11M7 10l5 5 5-5M5 20h14"),
    Recurring("M17 2l4 4-4 4M3 11V9a3 3 0 0 1 3-3h15M7 22l-4-4 4-4M21 13v2a3 3 0 0 1-3 3H3"),
    Categories("M3 3h8v8H3zM13 3h8v8h-8zM3 13h8v8H3zM13 13h8v8h-8z"),
    Phone("M9 2h6a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H9a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2z", "M11 18h2"),
    More("M3.8 12a1.2 1.2 0 1 0 2.4 0a1.2 1.2 0 1 0 -2.4 0", "M10.8 12a1.2 1.2 0 1 0 2.4 0a1.2 1.2 0 1 0 -2.4 0", "M17.8 12a1.2 1.2 0 1 0 2.4 0a1.2 1.2 0 1 0 -2.4 0"),
    Back("M15 5l-7 7 7 7"),
    Next("M9 5l7 7-7 7"),
    Search("M4 11a7 7 0 1 0 14 0a7 7 0 1 0 -14 0", "M16 16l5 5"),
    Close("M6 6l12 12M18 6L6 18"),
}

private fun vector(ic: Ic): ImageVector = ImageVector.Builder(
    defaultWidth = 24.dp, defaultHeight = 24.dp, viewportWidth = 24f, viewportHeight = 24f,
).apply {
    ic.paths.forEach { d ->
        addPath(
            pathData = addPathNodes(d), stroke = SolidColor(Color.Black), strokeLineWidth = 2f,
            strokeLineCap = StrokeCap.Round, strokeLineJoin = StrokeJoin.Round,
        )
    }
}.build()

@Composable
fun Icon24(ic: Ic, tint: Color, size: Dp = 24.dp, modifier: Modifier = Modifier) {
    val image = remember(ic) { vector(ic) }
    Image(imageVector = image, contentDescription = null, colorFilter = ColorFilter.tint(tint), modifier = modifier.size(size))
}
