package lan.rgs

import android.app.Activity
import android.app.AlertDialog
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.view.Gravity
import android.view.View
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast

class RangeDialog(private val owner: Activity, private val link: Link, private val selectFree: () -> Unit) {
    private val density = owner.resources.displayMetrics.density
    private fun dp(n: Int) = (n*density).toInt()
    private val accent = Color.rgb(99,227,190)
    private val dark = Color.rgb(24,39,50)
    private val body = LinearLayout(owner).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(dp(16),dp(8),dp(16),dp(4))
    }
    private val scroll = ScrollView(owner).apply { addView(body) }
    private val qualityBox = LinearLayout(owner).apply {
        orientation = LinearLayout.VERTICAL
        body.addView(this)
    }
    private val filterBox = LinearLayout(owner).apply {
        orientation = LinearLayout.VERTICAL
        body.addView(this)
    }
    private val dialog = AlertDialog.Builder(owner)
        .setTitle("建图范围")
        .setView(scroll)
        .setNegativeButton("关闭",null)
        .setNeutralButton("去自由视角选点") { _,_ -> selectFree() }
        .create()

    private fun line(text: String, title: Boolean = false, parent: LinearLayout = filterBox) = TextView(owner).apply {
        this.text = text
        textSize = if (title) 16f else 13f
        setTextColor(if (title) Color.WHITE else Color.rgb(197,212,222))
        setPadding(dp(3),dp(if (title) 12 else 5),dp(3),dp(4))
        parent.addView(this)
    }

    private fun meters(n: Double) = n.toString().removeSuffix(".0")

    private fun choices(field: String, values: List<Double>): Map<Double,Button> {
        val row = LinearLayout(owner)
        filterBox.addView(row)
        return values.associateWith { value ->
            Button(owner).apply {
                text = if (value == 0.0) "恢复全图" else meters(value)
                textSize = 15f
                gravity = Gravity.CENTER
                setPadding(0,0,0,0)
                isAllCaps = false
                setOnClickListener {
                    if (link.filter(field,value)) dialog.dismiss()
                    else Toast.makeText(owner,"设置未发送，请检查连接与选点",Toast.LENGTH_SHORT).show()
                }
                row.addView(this,LinearLayout.LayoutParams(0,dp(48),1f).apply {
                    setMargins(dp(3),dp(4),dp(3),dp(2))
                })
            }
        }
    }

    private val qualitySummary = line("",true,qualityBox)
    private val qualityRow = LinearLayout(owner).also { qualityBox.addView(it) }
    private val qualityGuide = line("",false,qualityBox)
    private val qualityButtons = QualityPreset.entries.associateWith { preset ->
        Button(owner).apply {
            text = "${preset.label}\n${preset.initialMm} mm"
            contentDescription = "${preset.label}，初始体素边长 ${preset.initialMm} 毫米"
            isSingleLine = false
            maxLines = 2
            isAllCaps = false
            setPadding(0,0,0,0)
            setAutoSizeTextTypeUniformWithConfiguration(11,15,1,android.util.TypedValue.COMPLEX_UNIT_SP)
            setOnClickListener {
                if (!link.setQuality(preset.wire))
                    Toast.makeText(owner,"未发送，请核对档位和连接",Toast.LENGTH_SHORT).show()
                refresh()
            }
            qualityRow.addView(this,LinearLayout.LayoutParams(0,dp(56),1f).apply {
                setMargins(dp(3),dp(6),dp(3),dp(2))
            })
        }
    }
    private var lastQuality: QualityState? = null
    private var lastBusy = false
    private val info = line("")
    private val distances: Map<Double,Button>
    private val radii: Map<Double,Button>
    private val restore: Button
    private val guide: TextView
    private var lastState: Pair<ScanRange,Boolean>? = null

    init {
        line("单帧采集上限（米）",true)
        line("距离与体素边长均为单目估计值。此处限制后续每帧的采集距离。实时保留半径在顶部单独设置，走动扫描可以覆盖更远的区域。")
        distances = choices("far_m",ScanRange.distances)
        line("锁定目标半径（米）",true)
        guide = line("")
        radii = choices("radius_m",ScanRange.radii)
        line("以当前自由视角中心为球心。锁定后，手机和电脑的预览、默认 PLY 导出和后续采集都限于球内。")
        restore = choices("radius_m",listOf(0.0)).getValue(0.0)
        line("恢复全图会显示之前隐藏的点，锁定期间漏扫的部分需补扫。")
    }

    fun show() {
        if (dialog.isShowing || link.scanRange() == null && link.quality() == null) return
        lastState = null
        lastQuality = null
        dialog.show()
        refresh()
        scroll.scrollTo(0,0)
    }

    fun dismiss() = dialog.dismiss()

    private fun style(b: Button, selected: Boolean, enabled: Boolean) {
        b.isEnabled = enabled
        b.isSelected = selected
        b.alpha = if (enabled || selected) 1f else .48f
        b.background = GradientDrawable().apply {
            cornerRadius = dp(10).toFloat()
            setColor(if (selected) accent else dark)
        }
        b.setTextColor(if (selected) dark else Color.WHITE)
    }

    private fun refreshQuality(q: QualityState?, busy: Boolean) {
        qualityBox.visibility = if (q == null) View.GONE else View.VISIBLE
        if (q == lastQuality && busy == lastBusy) return
        lastQuality = q
        if (q == null) return
        val voxel = q.voxelMm?.let { it.toString().removeSuffix(".0") + " mm" } ?: "—"
        val pending = q.next != q.current
        qualitySummary.text = buildString {
            append("当前 ${q.current.label}  ·  实际体素 $voxel")
            if (pending) append("\n下次新建  ${q.next.label}")
        }
        qualityButtons.forEach { (preset,button) ->
            style(button,preset == q.next,!busy && !q.loading && preset != q.next)
        }
        qualityGuide.text = buildString {
            append(when {
                q.loading -> "电脑正在加载模拟图，请稍后再选档。"
                busy -> "等待电脑确认…"
                pending -> "现有地图不变。点「${q.current.label}」取消预设，或在下次清图新建时应用。"
                q.hasPoints == true -> "地图已有点，选档只预设。下次手动清图新建时生效。"
                q.hasPoints == false -> "全图为空，选档后立即生效。"
                else -> "空图立即应用，已有点时仅预设。"
            })
            append("\n按钮标注初始体素边长，不能用它推断测距误差。")
        }
    }

    fun refresh() {
        if (!dialog.isShowing) return
        val state = link.scanRange()
        val q = link.qualityInfo()
        if (state == null && q == null) return dismiss()
        val busy = link.settingsBusy()
        val busyChanged = busy != lastBusy
        if (lastState == null || (lastQuality == null) != (q == null)) {
            dialog.setTitle(when {
                q == null -> "建图范围"
                state == null -> "重建档位"
                else -> "重建档位与范围"
            })
        }
        refreshQuality(q,busy)
        lastBusy = busy
        val selectButton = dialog.getButton(AlertDialog.BUTTON_NEUTRAL)
        filterBox.visibility = if (state == null) View.GONE else View.VISIBLE
        selectButton.visibility = filterBox.visibility
        if (state == null) {
            lastState = null
            return
        }
        val lock = link.canLock()
        val snapshot = state to lock
        if (snapshot == lastState && !busyChanged) return
        val region = if (state.radius == 0.0) "全图" else "半径 ${meters(state.radius)} 米"
        info.text = "电脑与手机共享  ·  $region\n范围内 ${state.visible} 点  /  已存 ${state.total} 点"
        val old = lastState
        lastState = snapshot
        if (!busyChanged && old != null && old.first.far == state.far && old.first.radius == state.radius &&
            old.second == lock && (old.first.visible > 0) == (state.visible > 0)) return

        distances.forEach { (v,b) -> style(b,v == state.far,!busy) }
        radii.forEach { (v,b) -> style(b,v == state.radius,lock && !busy) }
        style(restore,false,state.radius != 0.0 && !busy)
        guide.text = when {
            state.visible == 0 -> "当前范围内没有点，请先扫描或恢复全图。"
            !lock -> "先切换到自由视角，双击目标表面，再打开范围。"
            else -> "请确认目标位于画面中央，再点选半径。"
        }
        selectButton.isEnabled = !busy && !lock && state.visible > 0
    }
}
