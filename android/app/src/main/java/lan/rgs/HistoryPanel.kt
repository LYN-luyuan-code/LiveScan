package lan.rgs

import android.app.Activity
import android.app.AlertDialog
import android.graphics.Color
import android.text.Editable
import android.text.InputFilter
import android.text.TextWatcher
import android.view.Gravity
import android.view.View
import android.view.inputmethod.InputMethodManager
import android.widget.*

// Selection only fills the form. Connect and Start are explicit user actions.
internal class HistoryPanel(
    private val owner: Activity,
    private val host: EditText,
    private val port: EditText,
    private val key: EditText,
    private val entry: Button,
    private val message: (String?) -> Unit
) {
    private val form = HistoryForm()
    private var lookup = 0L
    private var loading = false
    private var changing = false
    private var available = true
    private var dialog: AlertDialog? = null
    private val alive get() = !owner.isFinishing && !owner.isDestroyed
    private fun dp(n: Int) = (n*owner.resources.displayMetrics.density).toInt()
    private fun toast(text: String) = Toast.makeText(owner,text,Toast.LENGTH_SHORT).show()

    init {
        val watcher = object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) = Unit
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) = Unit
            override fun afterTextChanged(s: Editable?) {
                if (changing) return
                cancelLookup()
                form.edit()
                key.hint = "配对码"
                message(null)
            }
        }
        listOf(host,port,key).forEach { it.addTextChangedListener(watcher) }
        entry.setOnClickListener {
            owner.getSystemService(InputMethodManager::class.java).hideSoftInputFromWindow(key.windowToken,0)
            cancelLookup()
            form.invalidatePending()
            refresh()
        }
        val initial = form.revision
        HistoryIo.submit(owner,{ list() }) { result ->
            if (alive && available && form.revision == initial) {
                result.onSuccess { it.firstOrNull()?.let(::select) }
                    .onFailure { message("历史记录读取失败，可手动连接或清空历史") }
            }
        }
    }

    fun active(connectionRequested: Boolean) {
        available = !connectionRequested
        entry.visibility = if (available) View.VISIBLE else View.GONE
        if (!available) {
            cancelLookup()
            dialog?.dismiss()
        }
    }

    fun cancelLookup() {
        lookup++
        if (loading) message(null)
        loading = false
    }

    private fun select(device: Computer) {
        changing = true
        try {
            host.setText(device.host)
            port.setText(device.port)
            key.text.clear()
        } finally { changing = false }
        form.select(device.target)
        key.hint = "已保存"
        message(null)
        dialog?.dismiss()
    }

    fun rejectCode() {
        form.edit()
        key.text.clear()
        key.hint = "配对码"
    }

    // A late decrypt cannot authorize a different form, another user click,
    // or any connection after backgrounding.
    fun resolve(target: String, connect: (String) -> Unit) {
        cancelLookup()
        val request = ++lookup
        val revision = form.revision
        val manual = key.text.toString().trim()
        if (manual.isNotEmpty() || !form.mayUse(target,revision)) {
            connect(manual)
            return
        }
        loading = true
        message("正在读取已保存的配对码…")
        HistoryIo.submit(owner,{ code(target) }) { result ->
            if (!alive || !available || request != lookup || !form.mayUse(target,revision)) return@submit
            loading = false
            result.onSuccess { connect(it) }.onFailure {
                rejectCode()
                message("无法读取已保存的配对码，请手动输入后连接")
                key.requestFocus()
            }
        }
    }

    // Created when the user submits the form. Link invokes this once and
    // only once, after both authenticated sockets return valid status.
    fun afterPairing(code: String): (String) -> Unit {
        if (key.text.isNotEmpty()) key.text.clear()
        val revision = form.revision
        return { address ->
            HistoryIo.submit(owner,{ remember(address,code) }) { result ->
                if (alive) {
                    if (result.isFailure) toast("此次配对成功，历史设备保存失败，可继续使用")
                    else if (form.revision == revision) {
                        form.select(address)
                        key.hint = "已保存"
                    }
                }
            }
        }
    }

    private fun refresh() {
        val request = ++lookup
        HistoryIo.submit(owner,{ list() }) { result ->
            if (!alive || !available || request != lookup) return@submit
            showList(result.getOrNull())
        }
    }

    private fun showList(devices: List<Computer>?) {
        dialog?.dismiss()
        val body = LinearLayout(owner).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16),dp(6),dp(16),dp(4))
        }
        body.addView(TextView(owner).apply {
            text = when {
                devices == null -> "读取失败。可清空历史记录，或返回手动连接。"
                devices.isEmpty() -> "还没有已配对的电脑。上传和模型均在线后自动保存，最多 10 台。"
                else -> "已配对 · 最近使用在前。选择只会填入地址，点「连接」或「开始」才会访问电脑。"
            }
            textSize = 14f
            setPadding(dp(6),0,dp(6),dp(8))
        })
        for (device in devices.orEmpty()) {
            val row = LinearLayout(owner).apply { gravity = Gravity.CENTER_VERTICAL }
            row.addView(Button(owner).apply {
                text = if (device.alias.isEmpty()) device.target else device.alias + "\n" + device.target
                contentDescription = "选择 " + text
                textSize = 14f
                isAllCaps = false
                gravity = Gravity.START or Gravity.CENTER_VERTICAL
                setPadding(dp(8),dp(6),dp(4),dp(6))
                setTextColor(Color.rgb(102,232,194))
                minHeight = dp(56)
                setOnClickListener { select(device) }
            },LinearLayout.LayoutParams(0,-2,1f))
            fun action(label: String, run: () -> Unit) {
                row.addView(Button(owner).apply {
                    text = label
                    textSize = 13f
                    contentDescription = label + " " + device.title
                    setPadding(0,0,0,0)
                    setOnClickListener { run() }
                },LinearLayout.LayoutParams(dp(50),dp(52)))
            }
            action("备注") { rename(device) }
            action("删除") { confirmRemove(device) }
            body.addView(row)
        }
        val builder = AlertDialog.Builder(owner).setTitle("历史设备")
            .setView(ScrollView(owner).apply { addView(body) })
            .setNegativeButton("关闭",null)
        if (devices == null || devices.isNotEmpty()) {
            builder.setNeutralButton("清空历史") { _,_ -> confirmRemove(null) }
        }
        dialog = builder.show()
    }

    private fun rename(device: Computer) {
        val input = EditText(owner).apply {
            hint = "备注名称，留空可取消备注"
            isSingleLine = true
            filters = arrayOf(InputFilter.LengthFilter(24))
            isSaveEnabled = false
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
            setText(device.alias)
            selectAll()
        }
        AlertDialog.Builder(owner).setTitle(device.target).setView(input)
            .setNegativeButton("取消",null)
            .setPositiveButton("保存") { _,_ ->
                val name = input.text.toString()
                HistoryIo.submit(owner,{ rename(device.target,name) }) { result ->
                    if (alive && available) {
                        if (result.isFailure) toast("备注保存失败")
                        refresh()
                    }
                }
            }.show()
    }

    private fun confirmRemove(device: Computer?) {
        AlertDialog.Builder(owner)
            .setTitle(if (device == null) "清空所有历史设备？" else "删除这台电脑？")
            .setMessage((device?.let { it.target + "\n" } ?: "") +
                "删除本机保存的地址、备注和配对码。电脑上的模型不受影响。")
            .setNegativeButton("取消",null)
            .setPositiveButton(if (device == null) "全部清空" else "删除") { _,_ ->
                dialog?.dismiss()
                cancelLookup()
                if (form.forget(device?.target)) {
                    host.text.clear()
                    port.text.clear()
                    key.text.clear()
                    key.hint = "配对码"
                    host.requestFocus()
                }
                val removal = lookup
                HistoryIo.submit(owner,{
                    if (device == null) clear() else remove(device.target)
                }) { result ->
                    if (alive && available && lookup == removal) {
                        if (result.isFailure) toast("删除失败，请重试")
                        message(null)
                        refresh()
                    }
                }
            }.show()
    }
}
