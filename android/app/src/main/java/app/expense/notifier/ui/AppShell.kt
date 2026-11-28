package app.expense.notifier.ui

import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.isImeVisible
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.navigation.NavGraph.Companion.findStartDestination
import androidx.navigation.NavType
import androidx.navigation.navArgument
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import kotlinx.coroutines.launch

private val MORE_PAGES = listOf("entries", "categories", "recurring", "devices", "import", "receipt", "status", "widget")

object Routes {
    const val HOME = "home"
    const val REVIEW = "review"
    const val ADD = "add"
    const val STATS = "stats"
    const val MORE = "more"
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun AppShell(vm: AppViewModel, username: String) {
    val nav = rememberNavController()
    val route = nav.currentBackStackEntryAsState().value?.destination?.route
    fun go(to: String) {
        // Home is the bottom of the stack: go back down to it (navigate + single top did nothing from the More page).
        if (to == Routes.HOME) {
            nav.popBackStack(Routes.HOME, inclusive = false)
            return
        }
        nav.navigate(to) {
            popUpTo(nav.graph.findStartDestination().id) { saveState = to != Routes.MORE }
            launchSingleTop = true
            restoreState = to != Routes.MORE
        }
    }

    // The screens pad themselves for the status bar and the keyboard, so the Scaffold adds no system insets (it
    // used to, which doubled the gap at the top). The tab bar is hidden while the keyboard is open: it would
    // leave an empty band between the form and the keys.
    androidx.compose.runtime.LaunchedEffect(vm.openRoute) {
        vm.openRoute?.let { route ->
            // day/<date> and daybar/<date> share one destination, so single-top would keep the day already open:
            // open these as a new page on top of Home instead.
            if (route.startsWith("day")) nav.navigate(route) { popUpTo(nav.graph.findStartDestination().id) } else go(route)
            vm.openRoute = null
        }
    }
    val keyboardOpen = WindowInsets.isImeVisible
    Scaffold(
        containerColor = Tokens.Bg,
        contentWindowInsets = WindowInsets(0, 0, 0, 0),
        bottomBar = { if (!keyboardOpen) BottomTabs(route, vm.pendingCount, ::go) },
    ) { padding ->
        // The default fade lasts 700 ms, which feels slow; 150 ms keeps the fade but stays out of the way.
        val fade = tween<Float>(150)
        NavHost(
            nav, startDestination = Routes.HOME, modifier = Modifier.padding(padding).fillMaxSize(),
            enterTransition = { fadeIn(fade) }, exitTransition = { fadeOut(fade) },
            popEnterTransition = { fadeIn(fade) }, popExitTransition = { fadeOut(fade) },
        ) {
            composable(Routes.HOME) {
                HomeScreen(
                    vm,
                    onOpenEntry = { nav.navigate("edit/$it") },
                    onViewAll = { nav.navigate("entries?month=$it") },
                )
            }
            composable(Routes.REVIEW) { ReviewScreen(vm, onEdit = { nav.navigate("edit/$it") }, onComplete = { nav.navigate("inbox/$it") }) }
            composable(Routes.ADD) { EntryFormScreen(vm, null) { nav.popBackStack() } }
            composable("edit/{id}", arguments = listOf(navArgument("id") { type = NavType.StringType })) { entry ->
                EntryFormScreen(vm, entry.arguments?.getString("id")) { nav.popBackStack() }
            }
            composable(
                "entries?month={month}",
                arguments = listOf(navArgument("month") { type = NavType.StringType; nullable = true; defaultValue = null }),
            ) { entry ->
                EntriesScreen(vm, entry.arguments?.getString("month"), onOpenEntry = { nav.navigate("edit/$it") }, onBack = { nav.popBackStack() })
            }
            composable(Routes.STATS) { StatsScreen(vm) }
            composable(Routes.MORE) { MoreScreen(username, vm.expenseOnly, vm::switchTracking, onOpen = { nav.navigate(it) }, onSignOut = vm::signOut) }
            composable("status") { StatusScreen(vm) { nav.popBackStack() } }
            composable("widget") { WidgetSettingsScreen { nav.popBackStack() } }
            composable("day/{date}", arguments = listOf(navArgument("date") { type = NavType.StringType })) { entry ->
                DayEntriesScreen(vm, entry.arguments?.getString("date").orEmpty(), onOpenEntry = { nav.navigate("edit/$it") }) { nav.popBackStack() }
            }
            composable("daybar/{date}", arguments = listOf(navArgument("date") { type = NavType.StringType })) { entry ->
                DayCategoriesScreen(vm, entry.arguments?.getString("date").orEmpty(), onOpenEntry = { nav.navigate("edit/$it") }) { nav.popBackStack() }
            }
            composable("categories") { CategoriesScreen(vm) { nav.popBackStack() } }
            composable("recurring") { RecurringScreen(vm) { nav.popBackStack() } }
            composable("devices") { DevicesScreen(vm) { nav.popBackStack() } }
            composable("import") { ImportScreen(vm, onBack = { nav.popBackStack() }, onOpen = { nav.navigate("import/$it") }) }
            composable("import/{id}", arguments = listOf(navArgument("id") { type = NavType.StringType })) { entry ->
                ImportDetailScreen(vm, entry.arguments?.getString("id").orEmpty(), onBack = { nav.popBackStack() }, onReview = { go(Routes.REVIEW) })
            }
            composable("receipt") {
                ReceiptScreen(vm, onBack = { nav.popBackStack() }, onOpen = { nav.navigate("receipt/$it") }, onAdd = { go(Routes.ADD) }, onImport = { nav.navigate("import") })
            }
            composable("receipt/{id}", arguments = listOf(navArgument("id") { type = NavType.StringType })) { entry ->
                ReceiptReviewScreen(vm, entry.arguments?.getString("id").orEmpty(), onDone = { nav.popBackStack() }, onSaved = {})
            }
            composable("inbox/{id}", arguments = listOf(navArgument("id") { type = NavType.StringType })) { entry ->
                InboxScreen(vm, entry.arguments?.getString("id").orEmpty()) { nav.popBackStack() }
            }
        }
    }
}

/** The same five tabs as the website: Home, Review, a round Add button in the middle, Stats, More. */
@Composable
private fun BottomTabs(current: String?, pending: Int, go: (String) -> Unit) {
    Box(Modifier.fillMaxWidth().background(Tokens.Card)) {
        Box(Modifier.fillMaxWidth().height(1.dp).background(Tokens.Line))
        Row(
            Modifier.fillMaxWidth().navigationBarsPadding().padding(horizontal = 8.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Tab(Routes.HOME, "Home", Ic.Home, current, go)
            Tab(Routes.REVIEW, "Review", Ic.Review, current, go, badge = pending)
            val adding = current == Routes.ADD
            Column(
                Modifier.weight(1f).heightIn(min = 52.dp).clickable(role = Role.Tab, onClickLabel = "Add entry") { go(Routes.ADD) },
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.Center,
            ) {
                Box(
                    Modifier.size(32.dp).clip(CircleShape).background(Tokens.Accent).then(
                        if (adding) Modifier.border(3.dp, Tokens.AccentSoft, CircleShape) else Modifier,
                    ),
                    contentAlignment = Alignment.Center,
                ) { Icon24(Ic.Add, Color.White, 20.dp) }
                Text("Add", color = if (adding) Tokens.Accent else Tokens.Muted, fontSize = 12.sp, fontWeight = FontWeight.Medium)
            }
            Tab(Routes.STATS, "Stats", Ic.Stats, current, go)
            Tab(Routes.MORE, "More", Ic.More, current, go)
        }
    }
}

@Composable
private fun androidx.compose.foundation.layout.RowScope.Tab(
    route: String, label: String, icon: Ic, current: String?, go: (String) -> Unit, badge: Int = 0,
) {
    val selected = current == route || (route == Routes.MORE && current != null && MORE_PAGES.any { current.startsWith(it) })
    val tint = if (selected) Tokens.Accent else Tokens.Muted
    Column(
        Modifier.weight(1f).heightIn(min = 52.dp).clickable(role = Role.Tab) { go(route) },
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.Center,
    ) {
        Box(Modifier.height(32.dp), contentAlignment = Alignment.Center) { Box {
            Icon24(icon, tint)
            if (badge > 0) {
                Box(
                    Modifier.align(Alignment.TopEnd).offset(x = 14.dp, y = (-8).dp).heightIn(min = 18.dp).widthIn(min = 18.dp)
                        .clip(CircleShape).background(Tokens.Out).padding(horizontal = 5.dp),
                    contentAlignment = Alignment.Center,
                ) { Text(badge.toString(), color = Color.White, fontSize = 11.sp, fontWeight = FontWeight.Bold) }
            }
        } }
        Text(label, color = tint, fontSize = 12.sp, fontWeight = FontWeight.Medium)
    }
}

@Composable
private fun MoreScreen(username: String, expenseOnly: Boolean, onMode: (Boolean) -> Unit, onOpen: (String) -> Unit, onSignOut: () -> Unit) {
    var confirm by remember { mutableStateOf(false) }
    var modeDialog by remember { mutableStateOf(false) }
    Column(Modifier.fillMaxSize().statusBarsPadding().verticalScroll(rememberScrollState()).padding(16.dp)) {
        Text("More", fontSize = 22.sp, fontWeight = FontWeight.SemiBold, color = Tokens.Text, modifier = Modifier.padding(vertical = 8.dp))
        Surface(shape = RoundedCornerShape(16.dp), color = Tokens.Card, border = BorderStroke(1.dp, Tokens.Line)) {
            Column {
                val rows = listOf(
                    Triple(Ic.Stats, "Tracking" to (if (expenseOnly) "Expenses only" else "Income and expenses"), "mode"),
                    Triple(Ic.Entries, "All entries" to "Search and filter by month", "entries"),
                    Triple(Ic.Receipt, "Receipt photo" to "Read a receipt or payment slip", "receipt"),
                    Triple(Ic.Import, "Import a statement" to "CSV, Excel or PDF statement", "import"),
                    Triple(Ic.Recurring, "Recurring entries" to "Rent, subscriptions, salary", "recurring"),
                    Triple(Ic.Phone, "Phone sync" to "Notifications and photo albums", "devices"),
                    Triple(Ic.Review, "Status" to "Is everything working?", "status"),
                    Triple(Ic.Categories, "Categories" to "Add, rename, colour or hide", "categories"),
                    Triple(Ic.Home, "Widget" to "Home-screen widget theme", "widget"),
                )
                rows.forEachIndexed { i, (icon, text, path) ->
                    if (i > 0) Box(Modifier.fillMaxWidth().padding(start = 72.dp).height(1.dp).background(Tokens.Line))
                    Row(
                        Modifier.fillMaxWidth().heightIn(min = 64.dp).clickable { if (path == "mode") modeDialog = true else onOpen(path) }.padding(horizontal = 16.dp, vertical = 10.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(12.dp),
                    ) {
                        Box(Modifier.size(44.dp).background(Tokens.AccentSoft, RoundedCornerShape(12.dp)), contentAlignment = Alignment.Center) {
                            Icon24(icon, Tokens.Accent)
                        }
                        Column(Modifier.weight(1f)) {
                            Text(text.first, fontWeight = FontWeight.SemiBold, color = Tokens.Text)
                            Text(text.second, fontSize = 13.sp, color = Tokens.Muted)
                        }
                        Icon24(Ic.Next, Tokens.Muted, 16.dp)
                    }
                }
            }
        }
        AppUpdateRow()
        Text("Signed in as $username", fontSize = 14.sp, color = Tokens.Muted, modifier = Modifier.padding(top = 24.dp, bottom = 8.dp))
        AppButton("Log out", { confirm = true }, Modifier.fillMaxWidth(), kind = Kind.DangerOutline)
    }
    if (modeDialog) {
        AlertDialog(
            onDismissRequest = { modeDialog = false },
            title = { Text("Tracking") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    listOf(false to "Income and expenses", true to "Expenses only").forEach { (only, label) ->
                        Row(
                            Modifier.fillMaxWidth().heightIn(min = 48.dp).clickable { onMode(only); modeDialog = false },
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            androidx.compose.material3.RadioButton(selected = expenseOnly == only, onClick = null)
                            Text(label, Modifier.padding(start = 12.dp))
                        }
                    }
                    Text("With \"Expenses only\", income is still recorded but hidden everywhere. Switch back at any time to see it again.", fontSize = 13.sp, color = Tokens.Muted)
                }
            },
            confirmButton = { TextButton(onClick = { modeDialog = false }) { Text("Close") } },
        )
    }
    if (confirm) {
        AlertDialog(
            onDismissRequest = { confirm = false },
            title = { Text("Log out?") },
            text = { Text("The phone stops sending notifications and photos until you sign in again.") },
            confirmButton = { Button(onClick = { confirm = false; onSignOut() }) { Text("Log out") } },
            dismissButton = { TextButton(onClick = { confirm = false }) { Text("Cancel") } },
        )
    }
}

/**
 * The installed version and, on tap, a check with the server: a newer release is downloaded and Android asks to
 * install it (the same path as the update notification), so a new version never needs an APK copied to the phone.
 */
@Composable
private fun AppUpdateRow() {
    val context = androidx.compose.ui.platform.LocalContext.current
    val scope = androidx.compose.runtime.rememberCoroutineScope()
    val installed = remember { app.expense.notifier.Installer.installedVersionCode(context) }
    var ready by remember { mutableStateOf(app.expense.notifier.Prefs(context).availableUpdate?.takeIf { it.versionCode > installed }) }
    var checking by remember { mutableStateOf(false) }
    fun toast(text: String) = android.widget.Toast.makeText(context, text, android.widget.Toast.LENGTH_LONG).show()
    fun install() = context.startActivity(android.content.Intent(context, app.expense.notifier.UpdateActivity::class.java))
    Surface(Modifier.padding(top = 16.dp), shape = RoundedCornerShape(16.dp), color = Tokens.Card, border = BorderStroke(1.dp, Tokens.Line)) {
        Row(
            Modifier.fillMaxWidth().heightIn(min = 64.dp).clickable(enabled = !checking) {
                if (ready != null) return@clickable install()
                checking = true
                scope.launch {
                    val check = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                        app.expense.notifier.UpdateClient(app.expense.notifier.Auth.session()).check(installed)
                    }
                    checking = false
                    when (check) {
                        is app.expense.notifier.UpdateCheck.Available -> {
                            app.expense.notifier.Prefs(context).availableUpdate = check.info
                            ready = check.info
                            install()
                        }
                        app.expense.notifier.UpdateCheck.UpToDate -> toast("You have the newest version.")
                        else -> toast("Could not reach the server. Try again later.")
                    }
                }
            }.padding(horizontal = 16.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Box(Modifier.size(44.dp).background(Tokens.AccentSoft, RoundedCornerShape(12.dp)), contentAlignment = Alignment.Center) {
                Icon24(Ic.Import, Tokens.Accent)
            }
            Column(Modifier.weight(1f)) {
                Text(if (ready != null) "Update to ${ready!!.versionName}" else "App update", fontWeight = FontWeight.SemiBold, color = Tokens.Text)
                Text(
                    when {
                        checking -> "Checking..."
                        ready != null -> "Tap to download and install"
                        else -> "Version ${app.expense.notifier.BuildConfig.VERSION_NAME} · tap to check for a new one"
                    },
                    fontSize = 13.sp, color = Tokens.Muted,
                )
            }
            Icon24(Ic.Next, Tokens.Muted, 16.dp)
        }
    }
}
