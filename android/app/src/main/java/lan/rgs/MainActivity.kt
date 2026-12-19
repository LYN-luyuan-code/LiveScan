package lan.rgs

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.content.pm.PackageManager
import android.graphics.BitmapFactory
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.InputType
import android.view.*
import android.view.inputmethod.InputMethodManager
import android.widget.*
import okio.ByteString
import java.util.concurrent.Executors


class MainActivity : Activity() {
    private val main = Handler(Looper.getMainLooper())
    private data class Incoming(val serial: Long, val bytes: ByteString)
    private val decoder = Executors.newSingleThreadExecutor()
    // Owned by the single JPEG decoder. Never send this buffer to the UI.
    private var compressed = ByteArray(128 * 1024)
    private val jpegBounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    private val latest = LatestFrame<Incoming> { decoder.execute(::decodeLatest) }
    private val link = Link(::receive)
    private lateinit var rangeButton: Button
    private lateinit var ranges: RangeDialog
    private var flushPosted = false
    private val flush = Runnable {
        flushPosted = false
        link.flushView()
    }
    private lateinit var camera: PhoneCamera
    private lateinit var light: Button
    private var permissionAsked = false
    private var paired = false
    private lateinit var history: HistoryPanel
    private lateinit var lensButton: Button
    private var chooseAfterPause = 0L
    private lateinit var preview: TextureView
    private lateinit var model: ImageView
    private lateinit var stage: LiveStage
    private lateinit var fields: LinearLayout
    private lateinit var destination: LinearLayout
    private lateinit var endpoint: TextView
    private lateinit var retry: Button
    private lateinit var liveButton: Button
    private var liveDialog: AlertDialog? = null
    private lateinit var radiusButton: Button
    private var radiusDialog: AlertDialog? = null
    private var radiusTitle: TextView? = null
    private var shownReach: Double? = null
    private var shownFar: Double? = null
    private var shownRadius: Double? = null
    private var radiusPending = false
    private var nextStats = 0L
    private var shownRevision = -1L
    private var shownLive: Boolean? = null
    private var shownBusy = false
    private lateinit var issue: TextView
    private val tabs = mutableMapOf<DisplayMode,Button>()
    private lateinit var stats: TextView
    private lateinit var host: EditText
    private lateinit var port: EditText
    private lateinit var key: EditText
    private lateinit var connect: Button
    private lateinit var followButton: Button
    private lateinit var orbitButton: Button
    private lateinit var motion: ViewMotion
    private lateinit var gestureHint: TextView
    private var legacyView = false
    private val mint = Color.rgb(99,227,190)
    private val ink = Color.rgb(12,21,30)
    private val panel = Color.rgb(30,45,57)

    private fun dp(n: Int) = (n*resources.displayMetrics.density).toInt()
    private fun bg(color: Int) = GradientDrawable().apply {
        cornerRadius = dp(12).toFloat()
        setColor(color)
    }
    private fun row() = LinearLayout(this).apply { gravity = Gravity.CENTER_VERTICAL }
    private fun LinearLayout.cell(child: View, weight: Float = 1f, height: Int = 48) {
        addView(child, LinearLayout.LayoutParams(0,dp(height),weight).apply { setMargins(dp(3),dp(3),dp(3),dp(3)) })
    }
    private fun button(title: String, primary: Boolean = false, action: () -> Unit) = Button(this).apply {
        text = title
        textSize = 15f
        isAllCaps = false
        setPadding(0,0,0,0)
        background = bg(if (primary) mint else panel)
        setTextColor(if (primary) ink else Color.WHITE)
        setOnClickListener { action() }
    }
    private fun field(title: String, type: Int) = EditText(this).apply {
        hint = title
        textSize = 14f
        isSingleLine = true
        inputType = type
        isSaveEnabled = false
        importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
        background = bg(panel)
        setPadding(dp(9),0,dp(9),0)
    }

    @Suppress("DEPRECATION")
    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        if (Build.VERSION.SDK_INT >= 30) window.setDecorFitsSystemWindows(false)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        val layout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(ink)
            setOnApplyWindowInsetsListener { v, insets ->
                if (Build.VERSION.SDK_INT >= 30) {
                    stats.visibility = if (insets.isVisible(WindowInsets.Type.ime())) View.GONE else View.VISIBLE
                    val edges = insets.getInsets(WindowInsets.Type.systemBars() or
                        WindowInsets.Type.displayCutout() or WindowInsets.Type.ime())
                    v.setPadding(dp(10),edges.top+dp(6),dp(10),edges.bottom+dp(8))
                } else {
                    v.setPadding(dp(10),insets.systemWindowInsetTop+dp(6),dp(10),insets.systemWindowInsetBottom+dp(8))
                }
                insets
            }
        }
        val top = row()
        lensButton = button("镜头") { chooseLens() }.apply {
            setTextColor(mint)
            setAutoSizeTextTypeUniformWithConfiguration(10,15,1,android.util.TypedValue.COMPLEX_UNIT_SP)
            maxLines = 1
        }
        val historyButton = button("历史设备") {}.apply {
            setTextColor(mint)
            setAutoSizeTextTypeUniformWithConfiguration(12,16,1,android.util.TypedValue.COMPLEX_UNIT_SP)
        }
        top.cell(lensButton,1.55f,44)
        top.cell(historyButton,1.6f,44)
        for (mode in DisplayMode.entries) {
            val tab = button(mode.label) { select(mode) }
            tabs[mode] = tab
            top.cell(tab,if (mode == DisplayMode.BOTH) 1.25f else 1f,44)
        }
        layout.addView(top)
        host = field("局域网 IPv4",InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI)
        port = field("端口",InputType.TYPE_CLASS_NUMBER).apply { setText("8765") }
        key = field("配对码",InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS)
        key.setOnEditorActionListener { _, action, _ ->
            if (action == android.view.inputmethod.EditorInfo.IME_ACTION_DONE) {
                getSystemService(InputMethodManager::class.java).hideSoftInputFromWindow(key.windowToken,0)
                true
            } else false
        }
        fields = row()
        fields.cell(host,2.2f)
        fields.cell(port,1f)
        fields.cell(key,1.55f)
        layout.addView(fields)
        issue = TextView(this).apply {
            setTextColor(Color.rgb(255,196,125))
            textSize = 13f
            setPadding(dp(6),0,dp(6),dp(4))
            visibility = View.GONE
        }
        layout.addView(issue)
        history = HistoryPanel(this,host,port,key,historyButton) { info ->
            if (info == null) issue.visibility = View.GONE else explain(info)
        }
        destination = row().apply { visibility = View.GONE }
        endpoint = TextView(this).apply {
            maxLines = 2
            setAutoSizeTextTypeUniformWithConfiguration(10,14,1,android.util.TypedValue.COMPLEX_UNIT_SP)
            setTextColor(mint)
            setPadding(dp(6),0,0,0)
        }
        retry = button("立即重试") { link.retryNow() }.apply { textSize = 13f }
        liveButton = button("实时 · 关") { toggleLive() }.apply {
            visibility = View.GONE
            textSize = 14f
            setAutoSizeTextTypeUniformWithConfiguration(11,14,1,android.util.TypedValue.COMPLEX_UNIT_SP)
        }
        radiusButton = button("实时半径") { chooseRadius() }.apply {
            visibility = View.GONE
            isSingleLine = false
            maxLines = 2
            setAutoSizeTextTypeUniformWithConfiguration(10,14,1,android.util.TypedValue.COMPLEX_UNIT_SP)
        }
        destination.cell(endpoint,2.95f,44)
        destination.cell(retry,1.2f,44)
        destination.cell(liveButton,1.28f,44)
        destination.cell(radiusButton,1.5f,44)
        destination.cell(button("修改") { editConnection() },.85f,44)
        layout.addView(destination)
        preview = TextureView(this)
        camera = PhoneCamera(preview,link) { stage.showFront(it) }
        model = object : ImageView(this) {
            override fun performClick(): Boolean {
                super.performClick()
                return true
            }
        }.apply {
            scaleType = ImageView.ScaleType.FIT_CENTER
            setBackgroundColor(Color.BLACK)
            contentDescription = "电脑回传的实时模型"
        }
        stage = LiveStage(this,preview,model)
        select(DisplayMode.BOTH)
        layout.addView(stage,LinearLayout.LayoutParams(-1,0,1f).apply { setMargins(dp(3),dp(7),dp(3),dp(6)) })
        bindGestures()
        stats = TextView(this).apply {
            textSize = 13f
            setTextColor(mint)
            setPadding(dp(6),dp(3),dp(6),dp(5))
            setLineSpacing(dp(3).toFloat(),1f)
        }
        layout.addView(stats)
        val controls = row()
        connect = button("连接") {
            if (paired) editConnection() else pair()
        }
        controls.cell(connect)
        controls.cell(button("开始",true) {
            chooseAfterPause = 0L
            if (camera.changing) {
                Toast.makeText(this,"镜头切换中，请等待相机就绪",Toast.LENGTH_SHORT).show()
            } else if (prepareCamera()) {
                if (paired) link.command("start") else pair(startAfterConnect = true)
            }
        })
        controls.cell(button("暂停") {
            history.cancelLookup()
            link.command("pause")
        })
        controls.cell(button("停止") {
            history.cancelLookup()
            link.command("stop")
        })
        controls.cell(button("重置") {
            val ticket = link.resetTicket()
            if (ticket == null) {
                Toast.makeText(this,"请先连接上传通道",Toast.LENGTH_SHORT).show()
                return@button
            }
            AlertDialog.Builder(this).setTitle("清空电脑上的模型？")
                .setMessage("已采集的点将被清除。之后需重新开始。" + pendingQualityNote())
                .setNegativeButton("取消",null)
                .setPositiveButton("清空") { _,_ ->
                    if (!link.confirmReset(ticket))
                        Toast.makeText(this,"连接已变化，请重新核对地图",Toast.LENGTH_SHORT).show()
                }.show()
        })
        light = button("补光") { camera.toggleTorch() }
        light.isEnabled = false
        controls.cell(light)
        layout.addView(controls)
        setContentView(layout)
    }

    private fun setPaired(value: Boolean) {
        paired = value
        history.active(value)
        chooseAfterPause = 0L
        connect.text = if (value) "断开" else "连接"
        issue.visibility = View.GONE
        destination.visibility = if (value) View.VISIBLE else View.GONE
        if (value) updateTarget()
        listOf(host,port,key).forEach { it.isEnabled = !value }
        fields.visibility = if (value) View.GONE else View.VISIBLE
        stage.waiting(value)
    }

    private fun editConnection() {
        link.disconnect()
        clearImage()
        setPaired(false)
        host.requestFocus()
        host.selectAll()
    }

    private fun updateTarget() {
        val state = link.retryText()
        val target = if (state.isEmpty()) link.target() else "${link.target()}\n$state"
        if (endpoint.text.toString() != target) endpoint.text = target
        retry.visibility = if (state.isEmpty()) View.GONE else View.VISIBLE
        updateLiveButton()
    }

    private fun updateLiveButton() {
        val revision = link.liveRevision()
        val enabled = link.liveMode()
        val busy = link.liveBusy()
        val radius = link.liveRadius()
        val sending = link.liveRadiusBusy()
        val reach = link.liveReach()
        val far = link.scanRange()?.far
        if (radius != shownRadius || enabled != shownLive || sending != radiusPending ||
            reach != shownReach || far != shownFar) {
            shownReach = reach
            shownFar = far
            if (radius != null) {
                val label = "保留 ${meters(radius)}"
                radiusButton.text = when {
                    sending -> "设置中…"
                    enabled == true -> "$label\n最远 ${measured(reach)}"
                    else -> label
                }
                radiusButton.contentDescription = "实时保留半径 ${meters(radius)}，最远点 ${measured(reach)}，点按调节"
                radiusTitle?.text = radiusExplanation(radius,enabled == true)
            }
        }
        if (revision == shownRevision && enabled == shownLive && busy == shownBusy &&
            radius == shownRadius && sending == radiusPending) return
        if (revision != shownRevision) {
            liveDialog?.dismiss()
            radiusDialog?.dismiss()
        }
        shownRadius = radius
        radiusPending = sending
        radiusButton.visibility = if (radius == null) View.GONE else View.VISIBLE
        if (radius != null) {
            radiusButton.isEnabled = !busy && !sending
            radiusButton.setTextColor(if (enabled == true) mint else Color.WHITE)
        }
        shownRevision = revision
        shownLive = enabled
        shownBusy = busy
        liveButton.visibility = if (enabled == null) View.GONE else View.VISIBLE
        if (enabled == null) return
        liveButton.isEnabled = !busy && !sending
        liveButton.isSelected = enabled
        liveButton.alpha = if (busy) .65f else 1f
        liveButton.text = when {
            busy -> "切换中…"
            enabled -> "实时 · 开"
            else -> "实时 · 关"
        }
        liveButton.contentDescription = when {
            busy -> "等待电脑确认建图模式"
            enabled -> "实时模式已开启。点按保留当前点并恢复累积建图"
            else -> "正在累积建图。点按了解并开启实时模式"
        }
        liveButton.background = bg(if (enabled) mint else panel)
        liveButton.setTextColor(if (enabled) ink else Color.WHITE)
    }

    private fun meters(value: Double) = value.toString().removeSuffix(".0") + " 米"

    private fun measured(value: Double?) =
        value?.let { String.format(java.util.Locale.ROOT,"%.2f 米",it) } ?: "—"

    private fun radiusExplanation(current: Double, enabled: Boolean) = buildString {
        append(if (enabled) "实时保留半径" else "预设半径 · 累积建图不受影响")
        append("  ${meters(current)}\n")
        if (enabled) append("估计最远点 ${measured(shownReach)}\n")
        shownFar?.let { append("单帧估计上限 ${meters(it)} · 可在「范围」调整\n") }
        append("\n距离为单目估计值。走动扫描才能累积更远的点。实时模式会删除手机周围半径外的点，扩大半径无法恢复。")
        if (enabled && (shownReach ?: 0.0) > current)
            append("\n等待下一帧有效定位裁剪。")
    }

    private fun chooseRadius() {
        val current = shownRadius ?: return
        val revision = shownRevision
        val enabled = shownLive == true
        val radii = link.liveRadiusOptions()
        if (current !in radii || revision != link.liveRevision()) return
        fun send(value: Double) {
            if (!link.setRadiusIfCurrent(value,revision))
                Toast.makeText(this,"未发送，请核对当前模式、半径和连接",Toast.LENGTH_SHORT).show()
            updateLiveButton()
        }
        val title = TextView(this).apply {
            textSize = 15f
            setTextColor(Color.WHITE)
            setPadding(dp(24),dp(20),dp(24),dp(8))
            text = radiusExplanation(current,enabled)
        }
        radiusTitle = title
        radiusDialog = AlertDialog.Builder(this)
            .setCustomTitle(title)
            .setOnDismissListener { if (radiusTitle === title) radiusTitle = null }
            .setSingleChoiceItems(radii.map(::meters).toTypedArray(),radii.indexOf(current)) { dialog,i ->
                dialog.dismiss()
                val value = radii[i]
                if (enabled && value < current) {
                    radiusDialog = AlertDialog.Builder(this)
                        .setTitle("缩小至 ${meters(value)}？")
                        .setMessage("下一帧有效定位到达时，电脑将删除手机周围 ${meters(value)} 之外的点。扩大半径也无法恢复。")
                        .setNegativeButton("取消",null)
                        .setPositiveButton("缩小并删除") { _,_ -> send(value) }
                        .show()
                } else if (value != current) send(value)
            }
            .setNegativeButton("取消",null)
            .show()
    }

    private fun pendingQualityNote(): String {
        val q = link.qualityInfo() ?: return ""
        return if (q.current != q.next) "\n\n清图后将应用预设档位「${q.next.label}」。" else ""
    }

    private fun toggleLive() {
        val current = shownLive ?: return
        if (shownBusy || liveDialog != null) return
        val revision = shownRevision
        fun send() {
            if (!link.setLiveIfCurrent(!current,revision))
                Toast.makeText(this,"未发送切换请求，请核对当前模式和连接",Toast.LENGTH_SHORT).show()
            updateLiveButton()
        }
        if (current) {
            send()
            return
        }
        val rule = shownRadius?.let {
            "实时模式以手机为中心，删除 ${meters(it)} 外的点，静止时不按时间清除。"
        } ?: "实时模式将按电脑设置保留附近的点。"
        liveDialog = AlertDialog.Builder(this)
            .setTitle("清空当前地图并开启实时模式？")
            .setMessage("电脑和手机将同步切换。当前地图和选区会被清空，未导出的点无法恢复。\n\n${rule}暂停或停止会保留最后画面。关闭后从当前点继续累积。" + pendingQualityNote())
            .setNegativeButton("取消",null)
            .setPositiveButton("清空并开启") { _,_ -> send() }
            .setOnDismissListener { liveDialog = null }
            .show()
    }

    private fun explain(message: String, field: EditText? = null) {
        issue.text = message
        issue.visibility = View.VISIBLE
        field?.requestFocus()
        field?.selectAll()
    }

    private fun pair(startAfterConnect: Boolean = false) {
        val ip = host.text.toString().trim()
        val number = port.text.toString().toIntOrNull() ?: 0
        if (number !in 1..65535) {
            explain("端口应为 1 到 65535 之间的数字",port)
            return
        }
        val target = lanAddress(ip,number)
        if (target == null || ip == "127.0.0.1") {
            explain("请填电脑的局域网 IPv4，只需数字和点，不含网址或端口",host)
            return
        }
        history.resolve(target) { code ->
            if (!code.matches(Regex("[a-zA-Z0-9]{8,128}"))) {
                explain("请核对电脑配对码，使用 8 到 128 位字母或数字",key)
                return@resolve
            }
            if (target != link.target()) motion.select(true)
            link.connect(ip,number,code,history.afterPairing(code))
            getSystemService(InputMethodManager::class.java).hideSoftInputFromWindow(key.windowToken,0)
            setPaired(true)
            if (startAfterConnect && hasCameraPermission()) link.command("start")
        }
    }

    private fun select(mode: DisplayMode) {
        stage.mode = mode
        latest.visible(mode != DisplayMode.CAMERA)
        for ((item,tab) in tabs) {
            val selected = item == mode
            tab.isSelected = selected
            tab.background = bg(if (selected) mint else panel)
            tab.setTextColor(if (selected) ink else Color.WHITE)
        }
    }

    private fun bindGestures() {
        val slop = ViewConfiguration.get(this).scaledTouchSlop.toFloat()
        motion = ViewMotion(slop) { command ->
            link.changeView(command)
            if (!flushPosted) {
                flushPosted = true
                model.postOnAnimation(flush)
            }
        }
        followButton = button("跟随") { motion.select(true) }
        orbitButton = button("自由") { motion.select(false) }
        val reset = button("复位") { motion.reset() }
        reset.contentDescription = "复位当前视角，保留地图"
        ranges = RangeDialog(this,link) { motion.select(false) }
        rangeButton = button("范围") {
            if (link.liveBusy() || link.liveRadiusBusy()) Toast.makeText(this,"等待电脑确认建图模式",Toast.LENGTH_SHORT).show()
            else if (link.filterBusy()) Toast.makeText(this,"等待电脑确认范围",Toast.LENGTH_SHORT).show()
            else ranges.show()
        }.apply { visibility = View.GONE }
        val modes = row()
        for (b in listOf(followButton,orbitButton,reset,rangeButton)) {
            b.textSize = 14f
            b.background.alpha = 225
            if (b === rangeButton)
                b.setAutoSizeTextTypeUniformWithConfiguration(10,14,1,android.util.TypedValue.COMPLEX_UNIT_SP)
            modes.addView(b,LinearLayout.LayoutParams(dp(if (b === rangeButton) 74 else 56),dp(44)).apply {
                setMargins(dp(2),dp(5),dp(3),0)
            })
        }
        stage.addViewModes(modes)
        gestureHint = TextView(this).apply {
            textSize = 12f
            setTextColor(Color.WHITE)
            background = bg(ink).apply { alpha = 200 }
            setPadding(dp(10),dp(4),dp(10),dp(4))
        }
        stage.addGestureHint(gestureHint)
        motion.select(true)

        fun bounds() = ModelRect(model.width,model.height)
        fun point(e: MotionEvent) = XY(e.x,e.y)
        var tap: XY? = null
        var doubleTap = false
        val detector = GestureDetector(this,object : GestureDetector.SimpleOnGestureListener() {
            override fun onDown(e: MotionEvent) = true
            override fun onSingleTapConfirmed(e: MotionEvent) = model.performClick()
            override fun onDoubleTap(e: MotionEvent): Boolean {
                doubleTap = bounds().uv(point(e)) != null
                return true
            }
        })
        model.setOnTouchListener { _, event ->
            val action = event.actionMasked
            if (action == MotionEvent.ACTION_DOWN) motion.followDragEnabled = link.viewControls()
            val box = bounds()
            if (action == MotionEvent.ACTION_DOWN) {
                motion.cancel()
                if (model.drawable == null || box.uv(point(event)) == null) return@setOnTouchListener false
                tap = point(event)
                doubleTap = false
            }
            val mousePan = event.buttonState and
                (MotionEvent.BUTTON_SECONDARY or MotionEvent.BUTTON_TERTIARY) != 0
            tap?.let {
                if (event.pointerCount != 1 || mousePan ||
                    kotlin.math.hypot(it.x-event.x,it.y-event.y) > slop) tap = null
            }
            detector.onTouchEvent(event)
            when (action) {
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    if (action == MotionEvent.ACTION_UP && doubleTap && tap != null && link.viewControls())
                        motion.focus(box,point(event))
                    tap = null
                    motion.cancel()
                }
                else -> {
                    val remaining = (0 until event.pointerCount).filterNot {
                        action == MotionEvent.ACTION_POINTER_UP && it == event.actionIndex
                    }.map { Contact(event.getPointerId(it),XY(event.getX(it),event.getY(it))) }
                    motion.touch(box,remaining,action != MotionEvent.ACTION_MOVE,mousePan)
                }
            }
            true
        }
        model.setOnGenericMotionListener { _, event ->
            if (event.actionMasked != MotionEvent.ACTION_SCROLL || model.drawable == null) false
            else {
                motion.wheel(bounds(),point(event),kotlin.math.exp(event.getAxisValue(MotionEvent.AXIS_VSCROLL)*.12f))
                true
            }
        }
    }

    private fun updateViewControls() {
        val legacy = link.viewSupport() == false
        if (legacy != legacyView) {
            legacyView = legacy
            motion.select(!legacy)
        }
        val range = link.scanRange()
        val quality = link.qualityInfo()
        val label = when {
            quality == null -> "范围"
            range == null -> "档位"
            else -> "档位/范围"
        }
        if (rangeButton.text != label) rangeButton.text = label
        rangeButton.visibility = if (range == null && quality == null) View.GONE else View.VISIBLE
        val locked = (range?.radius ?: 0.0) > 0.0
        if (rangeButton.isSelected != locked) {
            rangeButton.isSelected = locked
            rangeButton.setTextColor(if (locked) mint else Color.WHITE)
        }
        ranges.refresh()
        link.takeNotice()?.let { Toast.makeText(this,it,Toast.LENGTH_SHORT).show() }
        val following = motion.current.follow
        followButton.visibility = if (legacy) View.GONE else View.VISIBLE
        if (followButton.isSelected != following || orbitButton.isSelected == following) {
            followButton.isSelected = following
            orbitButton.isSelected = !following
            followButton.setTextColor(if (following) mint else Color.WHITE)
            orbitButton.setTextColor(if (following) Color.WHITE else mint)
        }
        val hint = when {
            following && link.viewControls() -> "跟随移动  ·  单指转动视角  ·  双指缩放"
            following -> "跟随移动  ·  双指缩放"
            link.viewControls() -> "单指旋转  ·  双指平移缩放  ·  双击选中心"
            else -> "单指旋转  ·  双指缩放"
        }
        val caption = if (locked) "选区 ${range!!.radius} m  ·  " +
            if (following) (if (link.viewControls()) "单指转动  ·  双指缩放" else "双指缩放")
            else "双击选中心  ·  双指平移缩放"
            else hint
        if (gestureHint.text != caption) gestureHint.text = caption
        gestureHint.visibility = if (model.drawable == null) View.GONE else View.VISIBLE
    }

    private fun clearImage() {
        liveDialog?.dismiss()
        radiusDialog?.dismiss()
        latest.clear()
        ranges.dismiss()
        model.setImageDrawable(null)
    }

    private fun receive(bytes: ByteString) {
        latest.offer(Incoming(link.viewGeneration(),bytes))
    }

    private fun decodeLatest() {
        val frame = latest.take()
        if (frame == null || frame.serial != link.viewGeneration()) {
            latest.complete()
            return
        }
        val bitmap = try {
            val size = frame.bytes.size
            if (size > compressed.size) compressed = ByteArray(Integer.highestOneBit(size-1) shl 1)
            frame.bytes.copyInto(0,compressed,0,size)
            BitmapFactory.decodeByteArray(compressed,0,size,jpegBounds)
            if (jpegBounds.outWidth == 960 && jpegBounds.outHeight == 640 && jpegBounds.outMimeType == "image/jpeg")
                BitmapFactory.decodeByteArray(compressed,0,size) else null
        } catch (_: RuntimeException) {
            null
        }
        bitmap?.prepareToDraw()
        main.post {
            try {
                if (bitmap != null && frame.serial == link.viewGeneration() && !isDestroyed) {
                    model.setImageBitmap(bitmap)
                    stage.received()
                }
            } finally {
                latest.complete()
            }
        }
    }

    private val refresh = object : Runnable {
        override fun run() {
            camera.updateRotation()
            link.tick()
            if (paired && !link.isActive()) {
                clearImage()
                setPaired(false)
                link.failure()?.let { problem ->
                    if (problem.auth) history.rejectCode()
                    explain("${link.target()} · ${problem.label}",if (problem.auth) key else host)
                }
            } else if (paired) updateTarget()
            updateViewControls()
            main.postDelayed(this,80)
            val now = android.os.SystemClock.uptimeMillis()
            if (now < nextStats) return
            nextStats = now + 220
            if (chooseAfterPause > 0L) {
                if (now >= chooseAfterPause) {
                    chooseAfterPause = 0L
                    Toast.makeText(this@MainActivity,"请等待暂停确认，再点镜头",Toast.LENGTH_SHORT).show()
                } else if (link.canChangeLens()) {
                    chooseAfterPause = 0L
                    chooseLens()
                }
            }
            val label = if (camera.changing) "切换中" else "镜头 " + (camera.selected?.short ?: "")
            if (lensButton.text != label) lensButton.text = label
            camera.notice?.let {
                camera.notice = null
                Toast.makeText(this@MainActivity,it,Toast.LENGTH_LONG).show()
            }
            light.isEnabled = camera.hasFlash
            light.alpha = if (light.isEnabled) 1f else .45f
            val lightText = if (camera.torch) "关灯" else "补光"
            if (light.text != lightText) light.text = lightText
            val feedback = link.alignmentText()
            val info = buildString {
                appendLine(link.summary())
                appendLine(if (hasCameraPermission()) camera.status else "请在系统设置中允许相机")
                append(link.captureText(camera.selected?.front!=null))
                if (feedback.isNotEmpty()) append("\n$feedback")
            }
            if (stats.text.toString() != info) stats.text = info
        }
    }

    private fun chooseLens() {
        if (camera.changing) return
        history.cancelLookup()
        if (!link.canChangeLens()) {
            AlertDialog.Builder(this).setTitle("暂停后切换镜头？")
                .setMessage("等电脑确认最后一帧后再换镜头。保留当前地图，切换完请对准刚扫过的区域，点「开始」继续。")
                .setNegativeButton("取消",null)
                .setPositiveButton("暂停并选择") { _,_ ->
                    link.command("pause")
                    chooseAfterPause = android.os.SystemClock.uptimeMillis()+6000
                }.show()
            return
        }
        val entries = camera.cameras
        if (entries.isEmpty()) {
            Toast.makeText(this,"请先允许相机并等待后摄就绪",Toast.LENGTH_SHORT).show()
            return
        }
        val selected = entries.indexOf(camera.selected)
        fun switch(option: CameraOption) {
            val message = if (camera.select(option)) {
                if (option.front!=null && stage.mode==DisplayMode.MODEL) select(DisplayMode.BOTH)
                "切换后对准已扫区域，点「开始」继续"
            } else "请暂停并等待上一帧确认后再切换"
            Toast.makeText(this,message,Toast.LENGTH_SHORT).show()
        }
        val title = if (entries.any { it.front!=null }) "镜头 · 保留地图"
            else "后摄 · 未检测到支持同步的前后双摄"
        AlertDialog.Builder(this)
            .setTitle(title)
            .setSingleChoiceItems(entries.map { it.label }.toTypedArray(),selected) { dialog,i ->
                dialog.dismiss()
                if (i != selected) {
                    val option = entries[i]
                    if (option.front==null) switch(option)
                    else AlertDialog.Builder(this).setTitle("开启前后双摄建模？")
                        .setMessage("开启后立即显示本机前摄小窗。连接支持双摄的电脑并开始后才上传两路画面。请避开人脸和私密区域。先对准有纹理的静物，再原地缓慢转身约半圈，让前摄看到后摄扫过的区域。保持慢速，直到显示已融合。未标定时只写入后摄，尺寸与位置仍可能有误差。")
                        .setNegativeButton("取消",null)
                        .setPositiveButton("开启双摄") { _,_ -> switch(option) }.show()
                }
            }.setNegativeButton("取消",null).show()
    }

    private fun hasCameraPermission() =
        checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED

    private fun prepareCamera(): Boolean {
        if (!hasCameraPermission()) {
            if (!permissionAsked) {
                permissionAsked = true
                requestPermissions(arrayOf(Manifest.permission.CAMERA),1)
            } else Toast.makeText(this,"请在系统设置中允许相机",Toast.LENGTH_SHORT).show()
            return false
        }
        camera.resume()
        return true
    }

    override fun onResume() {
        super.onResume()
        link.resumeForeground(prepareCamera())
        if (link.isActive()) setPaired(true)
        main.post(refresh)
    }

    override fun onPause() {
        chooseAfterPause = 0L
        main.removeCallbacks(refresh)
        model.removeCallbacks(flush)
        flushPosted = false
        history.cancelLookup()
        link.suspendForBackground()
        clearImage()
        camera.pause()
        super.onPause()
    }

    override fun onDestroy() {
        camera.close()
        link.close()
        decoder.shutdown()
        super.onDestroy()
    }
}
