package app.expense.notifier

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.widget.ArrayAdapter
import android.widget.LinearLayout
import android.widget.ListView
import android.widget.TextView

/** Lists the apps you can open from the launcher; ticking one makes its notifications get forwarded. */
class AppPickerActivity : Activity() {
    private data class Row(val label: String, val pkg: String)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        title = "Apps to forward"
        val prefs = Prefs(this)

        val launcher = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        val rows = packageManager.queryIntentActivities(launcher, 0)
            .map { Row(it.loadLabel(packageManager).toString(), it.activityInfo.packageName) }
            .filter { it.pkg != packageName }
            .distinctBy { it.pkg }
            .sortedBy { it.label.lowercase() }
        val chosen = prefs.allowedPackages
        val ordered = rows.sortedByDescending { it.pkg in chosen }  // picked apps first

        val list = ListView(this).apply { choiceMode = ListView.CHOICE_MODE_MULTIPLE }
        list.adapter = ArrayAdapter(
            this,
            android.R.layout.simple_list_item_multiple_choice,
            ordered.map { "${it.label}\n${it.pkg}" },
        )
        ordered.forEachIndexed { index, row -> list.setItemChecked(index, row.pkg in chosen) }
        list.setOnItemClickListener { _, _, _, _ ->
            val picked = HashSet<String>()
            // Keep picks for apps that are not in the list (for example added earlier).
            picked.addAll(prefs.allowedPackages.filter { pkg -> ordered.none { it.pkg == pkg } })
            for (index in ordered.indices) if (list.isItemChecked(index)) picked.add(ordered[index].pkg)
            prefs.allowedPackages = picked
        }

        val hint = TextView(this).apply {
            text = "Tick your bank and payment apps. Also add them on the tracker's Phone notifications page, " +
                "using the package name shown under each app."
            textSize = 13f
            setPadding(16, 16, 16, 16)
        }
        setContentView(LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            addView(hint)
            addView(list, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f))
        })
    }
}
