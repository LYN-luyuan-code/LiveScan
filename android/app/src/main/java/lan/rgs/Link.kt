package lan.rgs

import okhttp3.*
import okio.ByteString
import okio.ByteString.Companion.toByteString
import org.json.JSONObject
import org.json.JSONArray
import java.io.EOFException
import java.net.*
import java.util.concurrent.TimeUnit

data class XY(val x: Float, val y: Float)
data class ViewCommand(
    val yaw: Float = 0f, val pitch: Float = 0f, val zoom: Float = 1.4f, val follow: Boolean = true,
    val pan: XY? = null, val cursor: XY? = null, val focus: XY? = null, val fit: Boolean = false
)

internal enum class QualityPreset(val wire: String, val label: String, val initialMm: Int) {
    FAST("fast","流畅",12), BALANCED("balanced","均衡",8),
    HIGH("high","高清",5), ULTRA("ultra","精细",3);

    companion object {
        fun parse(value: Any?) = entries.firstOrNull { it.wire == value }
    }
}

internal data class QualityState(
    val current: QualityPreset, val next: QualityPreset, val voxelMm: Double?,
    val hasPoints: Boolean?, val loading: Boolean
) {
    companion object {
        fun from(msg: JSONObject): QualityState? {
            if (msg.opt("quality_controls") != 1) return null
            val current = QualityPreset.parse(msg.opt("quality")) ?: return null
            val next = QualityPreset.parse(msg.opt("next_quality")) ?: return null
            val mm = (msg.opt("voxel_mm") as? Number)?.toDouble()?.takeIf { it.isFinite() && it > 0.0 }
            // The selected region can be empty while the map still contains points.
            val total = (msg.opt("map_points") as? Number)?.toLong()?.takeIf { it >= 0 }
            return QualityState(current,next,mm,total?.let { it > 0 },msg.optString("source") == "loading")
        }
    }
}

data class ScanRange(val far: Double, val radius: Double, val visible: Int, val total: Int) {
    companion object {
        val distances = listOf(1.5,3.0,5.0,8.0)
        val liveRadii = listOf(1.0,1.5,2.0,3.0,5.0,8.0)
        private val supportedRadii = liveRadii + listOf(12.0,16.0)

        fun advertisedRadii(msg: JSONObject): List<Double> {
            if (msg.opt("live_radius_controls") != 1) return emptyList()
            if (!msg.has("live_radius_options_m")) return liveRadii
            val choices = msg.optJSONArray("live_radius_options_m") ?: return emptyList()
            return supportedRadii.filter { value ->
                (0 until choices.length()).any { (choices.opt(it) as? Number)?.toDouble() == value }
            }
        }
        val radii = listOf(.25,.5,1.0,2.0)
        fun from(msg: JSONObject): ScanRange? {
            if (msg.optInt("filter_controls") != 1) return null
            val far = msg.optDouble("far_m")
            val radius = msg.optDouble("radius_m")
            if (far !in distances || radius != 0.0 && radius !in radii) return null
            val visible = msg.optInt("points").coerceAtLeast(0)
            return ScanRange(far,radius,visible,msg.optInt("map_points",visible).coerceAtLeast(visible))
        }
    }
}

// Network stack messages can include URLs and headers. Only these labels reach the UI.
internal data class ConnectionProblem(val label: String, val stop: Boolean = false, val auth: Boolean = false)

internal fun connectionProblem(http: Int?, cause: Throwable): ConnectionProblem {
    if (http != null && http != 101) return when (http) {
        401 -> ConnectionProblem("HTTP 401 · 配对码错误，请重新填写",true,true)
        403 -> ConnectionProblem("HTTP 403 · 电脑拒绝访问，请检查局域网",true)
        404 -> ConnectionProblem("HTTP 404 · 请检查电脑地址、端口和服务",true)
        409 -> ConnectionProblem("HTTP 409 · 采集端占用")
        503 -> ConnectionProblem("HTTP 503 · 服务忙或查看端已满")
        in 200..399 -> ConnectionProblem("HTTP $http · 未升级为 WebSocket，请核对端口",true)
        else -> ConnectionProblem("HTTP $http · 握手失败",http in 400..499 && http !in listOf(408,425,429))
    }
    val chain = generateSequence(cause) { it.cause }.take(6).toList()
    val detail = chain.joinToString(" ") { it.message.orEmpty() }.uppercase()
    fun mentions(vararg codes: String) = codes.any { it in detail }
    return when {
        chain.any { it is SecurityException } || mentions("EACCES","EPERM","PERMISSION DENIED","NOT PERMITTED","CLEARTEXT") ->
            ConnectionProblem("网络权限受限，请检查应用 WLAN / 局域网权限")
        chain.any { it is SocketTimeoutException } || mentions("ETIMEDOUT","TIMED OUT","TIMEOUT") ->
            ConnectionProblem("连接超时，请核对地址和网络")
        chain.any { it is NoRouteToHostException || it is UnknownHostException } ||
            mentions("ENETUNREACH","EHOSTUNREACH","ENETDOWN","NO ROUTE","UNREACHABLE") ->
            ConnectionProblem("网络不可达，请检查 WLAN")
        mentions("ECONNREFUSED","CONNECTION REFUSED") -> ConnectionProblem("连接被拒绝，请核对端口和服务")
        chain.any { it is ProtocolException } -> ConnectionProblem("WebSocket 握手或协议错误")
        chain.any { it is ConnectException } -> ConnectionProblem("连接失败，请核对地址和端口")
        chain.any { it is SocketException || it is EOFException } ||
            mentions("BROKEN PIPE","UNEXPECTED END","CLOSED","RESET BY PEER") -> ConnectionProblem("网络中断或对端断开")
        else -> ConnectionProblem("网络通信失败，请检查 WLAN")
    }
}

internal fun lanAddress(host: String, port: Int): String? {
    val octets = host.split('.')
    if (port !in 1..65535 || octets.size != 4 ||
        octets.any { it.length !in 1..3 || it.any { c -> c !in '0'..'9' } || it.toInt() > 255 }) return null
    val ip = octets.map { it.toInt() }
    if (!(ip[0] == 10 || ip[0] == 192 && ip[1] == 168 ||
          ip[0] == 172 && ip[1] in 16..31 || host == "127.0.0.1")) return null
    return "${ip.joinToString(".")}:$port"
}

// The UI drives tick() while visible. Callbacks and JPEG worker share the same lock.
class Link(private val image: (ByteString) -> Unit) {
    private val client = OkHttpClient.Builder()
        .connectTimeout(4, TimeUnit.SECONDS).pingInterval(5, TimeUnit.SECONDS)
        .proxy(Proxy.NO_PROXY).followRedirects(false)
        .addInterceptor { chain ->
            chain.proceed(chain.request().newBuilder().removeHeader("Sec-WebSocket-Extensions").build())
        }.build()
    private var address = ""
    private var key = ""
    private var active = false
    private var pairedOnce: ((String) -> Unit)? = null
    private var background = false
    private var resumeScan = false
    private var blocked: ConnectionProblem? = null
    private var desired = ""
    private var needFreshMap = true
    private var resetPending = false
    private var previousMap = false
    private var actual = ""
    private var pending = ""
    private var commandAt = 0L
    private val inflight = linkedMapOf<Int,Long>()
    private var version = 0
    private var frontState = "off"
    private var imuActive = false
    private var gravityEnabled = false
    private var gravityDone = false
    private var lastFrameNs = 0L
    private var resetSerial = 0L
    private var alignment = ""
    private var level = ""
    private var matches = 0
    private var rejected = 0
    private var reason = ""
    private var seq = 0
    private var epoch = 0L
    private var rtt = "—"
    private var points = 0
    private var count = 0
    private var fps = 0
    private var windowStart = now()
    private var error = ""
    private var angle = JSONObject().put("type","view").put("yaw",0).put("pitch",0).put("zoom",1.4)
    private var follow = true
    private var hasView = false
    private var dirty = false
    private var drag: ViewCommand? = null
    private var range: ScanRange? = null
    private var filterSent: Pair<String,Double>? = null
    private var filterAt = 0L
    private var qualityState: QualityState? = null
    private var qualitySent: QualityPreset? = null
    private var qualityAt = 0L
    private var live: Boolean? = null
    private var liveSent: Boolean? = null
    private var radius: Double? = null
    private var radiusOptions = emptyList<Double>()
    private var reach: Double? = null
    private var radiusSent: Double? = null
    private var liveAt = 0L
    private var liveRevision = 0L
    private var notice: String? = null
    private var picked = false
    private var viewSerial = 0L
    private var scanSerial = 0L
    private fun now() = System.nanoTime()/1_000_000

    private inner class Channel(val path: String) : WebSocketListener() {
        var socket: WebSocket? = null
        var ready = false
        var extended = false
        var controls = false
        var pair = false
        var imu = false
        var label = "离线"
        var retryAt = 0L
        var delay = 500L
        var opened = 0L

        var lastStatus = 0L
        var failed = false

        fun clear(graceful: Boolean = false) {
            val old = socket
            val close = graceful && ready
            socket = null
            ready = false
            pair = false
            imu = false
            if (this === scan) {
                epoch++
                version = 0
                gravityEnabled = false
                scanSerial++
                actual = ""
                // An interrupted reset is ambiguous. Never replay it on another socket.
                if (resetPending) {
                    resetPending = false
                    needFreshMap = true
                    desired = ""
                    error = "重置未确认，请核对电脑地图"
                }
                pending = ""
                inflight.clear()
                rtt = "—"
            } else {
                viewSerial++
                drag = null
                range = null
                picked = false
                filterSent = null
                notice = when {
                    !active -> null
                    qualitySent != null -> "档位未确认，重连后请核对"
                    liveSent != null || radiusSent != null -> "实时设置未确认，重连后请核对"
                    else -> null
                }
                qualityState = null
                qualitySent = null
                radius = null
                radiusOptions = emptyList()
                reach = null
                radiusSent = null
                liveRevision++
                live = null
                liveSent = null
            }
            if (close) old?.close(1000,null) else old?.cancel()
        }

        fun restart() {
            retryAt = 0
            delay = 500
            failed = false
            label = "连接中"
        }

        fun retry(reason: String, graceful: Boolean = false) {
            clear(graceful)
            failed = true
            label = reason
            retryAt = now()+delay
            delay = (delay*2).coerceAtMost(8000L)
        }

        fun tick(t: Long) {
            if (socket != null) {
                if (!ready && t-opened > 8000) retry("握手超时")
                if (ready && this === view && t-lastStatus > 12000) retry("模型状态超时")
                return
            }
            if (t < retryAt) return
            val req = Request.Builder().url("ws://$address/ws/$path").header("X-Scan-Key", key).build()
            opened = t
            try {
                socket = client.newWebSocket(req, this)
            } catch (denied: SecurityException) {
                retry(connectionProblem(null,denied).label)
            }
        }

        override fun onClosing(webSocket: WebSocket, code: Int, reason: String) = synchronized(this@Link) {
            if (socket === webSocket) retry("电脑断开 ($code)",graceful = true)
        }

        override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) = synchronized(this@Link) {
            if (socket !== webSocket) return@synchronized
            val problem = connectionProblem(response?.code,t)
            if (problem.stop) block(problem) else retry(problem.label)
        }

        override fun onMessage(webSocket: WebSocket, bytes: ByteString) = synchronized(this@Link) {
            if (socket === webSocket && this === view && ready && bytes.size in 2..(4*1024*1024))
                image(bytes)
        }

        override fun onMessage(webSocket: WebSocket, text: String) = synchronized(this@Link) {
            if (socket !== webSocket) return@synchronized
            val msg = runCatching { JSONObject(text) }.getOrNull() ?: return@synchronized
            when (msg.optString("type")) {
                "status" -> {
                    if (msg.optInt("version") != 1) {
                        block(ConnectionProblem("协议版本不符，请检查电脑服务",true))
                        return@synchronized
                    }
                    points = msg.optInt("points")
                    val first = !ready
                    if (first) {
                        val versions = msg.optJSONArray("frame_versions")
                        extended = versions != null && (0 until versions.length()).any { versions.opt(it) == 3 }
                        if (!extended) {
                            block(ConnectionProblem("需要 RGS3，请升级电脑服务并启用纯视觉模型",true))
                            return@synchronized
                        }
                        controls = msg.optInt("view_controls") == 2
                    }
                    pair = msg.opt("rig_controls") == 1
                    imu = msg.opt("imu_controls") == 1
                    lastStatus = now()
                    failed = false
                    ready = true
                    delay = 500
                    label = "在线"
                    if (this === scan) {
                        gravityEnabled = msg.opt("gravity_controls") == 1
                        if (inflight.isEmpty()) feedback(msg)
                        if (msg.optString("alignment") == "vision" || msg.optInt("map_points") > 0)
                            gravityDone = true
                        val state = msg.optString("state")
                        if (first) {
                            version = 3
                            val source = msg.optString("source")
                            val empty = source == "none" && msg.optInt("frames",-1) == 0 &&
                                msg.optInt("points") == 0 && msg.optInt("map_points") == 0
                            previousMap = !empty
                            if (source != "phone" || lastFrameNs == 0L || msg.optInt("frame_version",3) != 3)
                                needFreshMap = true
                        } else if (pending == "reset") {
                            if (state != "idle") {
                                retry("重置未确认")
                                return@synchronized
                            }
                            beginMap()
                        }
                        actual = if (first) "" else state
                        pending = ""
                        reconcile()
                    } else {
                        if (first) dirty = hasView
                        receiveLive(msg)
                        receiveQuality(msg)
                        range = ScanRange.from(msg)
                        if (range?.total == 0) picked = false
                        filterSent?.let { (field,value) ->
                            if (range != null && msg.optDouble(field) == value) {
                                filterSent = null
                                notice = when {
                                    field == "far_m" -> "后续扫描距离已设为 $value 米"
                                    value == 0.0 -> "已恢复全图"
                                    else -> "已锁定半径 $value 米"
                                }
                            }
                        }
                        rejected = msg.optInt("rejected",rejected)
                        if (!scan.ready || inflight.isEmpty()) feedback(msg)
                    }
                    // Both authenticated sockets must be ready at the same time.
                    // Consume before calling out so reconnect and status cannot replay it.
                    if (active && scan.ready && view.ready) {
                        val notify = pairedOnce
                        pairedOnce = null
                        if (notify != null) runCatching { notify(address) }
                    }
                }
                "ack" -> if (this === scan) {
                    val sentAt = inflight.remove(msg.optLong("seq").toInt()) ?: return@synchronized
                    rtt = "${now()-sentAt} ms"
                    count++
                    if (msg.optString("alignment") == "vision") gravityDone = true
                    error = ""
                    feedback(msg)
                }
                "error" -> if (this === scan) {
                    inflight.keys.firstOrNull()?.let { inflight.remove(it) }
                    val detail = msg.optString("message")
                    if (detail.contains("reset",true) || detail.contains("version",true) || detail.contains("重置")) {
                        needFreshMap = true
                        previousMap = true
                        desired = ""
                        epoch++
                        error = "地图输入不兼容，请先检查电脑地图"
                    } else error = "PC 拒绝数据"
                    if (pending.isNotEmpty()) retry("控制失败")
                } else {
                    notice = if (qualitySent != null) "电脑拒绝切换档位，请核对当前地图"
                        else if (radiusSent != null) "电脑拒绝设置实时半径"
                        else if (liveSent != null) "电脑拒绝切换，建图模式以电脑状态为准"
                        else safeText(msg.optString("message","电脑拒绝此操作")).take(80)
                    qualitySent = null
                    liveSent = null
                    radiusSent = null
                    filterSent = null
                }
            }
            Unit
        }
    }

    private val scan = Channel("scan")
    private val view = Channel("view")

    private fun safeText(text: String): String =
        if (key.isNotEmpty() && text.contains(key,true) || text.contains("key",true)) "电脑返回错误"
        else text.replace('\n',' ').replace('\r',' ')

    private fun feedback(msg: JSONObject) {
        if (!msg.has("alignment")) return
        alignment = msg.optString("alignment")
        frontState = msg.optString("front_state","off")
        imuActive = msg.optString("imu_state") == "active"
        level = when (msg.optString("level_source")) {
            "accel" -> " · 加速度校平"
            "gravity" -> " · 重力校平"
            "camera" -> " · 首帧方向"
            else -> ""
        }
        matches = msg.optInt("matches")
        reason = safeText(msg.optString("reason")).take(28)
    }

    @Synchronized fun frameVersion() = version
    @Synchronized fun mapGeneration() = resetSerial
    @Synchronized fun viewSupport(): Boolean? = if (view.ready) view.extended else null
    @Synchronized fun viewControls() = view.ready && view.extended && view.controls
    @Synchronized fun viewGeneration() = viewSerial
    @Synchronized fun scanRange() = range
    @Synchronized fun filterBusy() = filterSent != null
    @Synchronized fun takeNotice(): String? = notice.also { notice = null }
    @Synchronized fun canLock() = viewControls() && !follow && picked && (range?.visible ?: 0) > 0

    @Synchronized fun quality(): String? = qualityState?.current?.wire
    @Synchronized fun nextQuality(): String? = qualityState?.next?.wire
    @Synchronized fun voxelMm(): Double? = qualityState?.voxelMm
    @Synchronized fun qualityBusy() = qualitySent != null
    @Synchronized internal fun qualityInfo() = qualityState
    @Synchronized internal fun settingsBusy() = qualitySent != null || filterSent != null ||
        liveSent != null || radiusSent != null || resetPending

    // Only next_quality confirms a preset. The current map may keep a
    // different preset until the user explicitly creates an empty map.
    private fun receiveQuality(msg: JSONObject) {
        val updated = QualityState.from(msg)
        val old = qualityState
        qualityState = updated
        val requested = qualitySent ?: return
        if (updated != null && updated.next != requested) return
        qualitySent = null
        notice = when {
            updated == null -> "电脑未确认重建档位"
            updated.current != requested -> "已预设${requested.label}，下次新建时生效"
            old != null && old.current == requested && old.next != requested -> "已取消预设，保留${requested.label}"
            else -> "已切换至${requested.label}"
        }
    }

    @Synchronized fun setQuality(preset: String): Boolean {
        val state = qualityState ?: return false
        val selected = QualityPreset.parse(preset) ?: return false
        if (!view.ready || state.loading || state.next == selected || settingsBusy()) return false
        val socket = view.socket ?: return false
        if (socket.queueSize() > 4096L) return false
        val msg = JSONObject().put("type","quality").put("preset",selected.wire)
        if (!socket.send(msg.toString())) return false
        qualitySent = selected
        qualityAt = now()
        notice = null
        return true
    }

    // Only /ws/view status can change the displayed mode. A pending value
    // is never a desired state to reconcile after disconnect.
    private fun receiveLive(msg: JSONObject) {
        val mode = if (msg.opt("live_controls") == 1) msg.opt("live_mode") as? Boolean else null
        val choices = if (mode != null) ScanRange.advertisedRadii(msg) else emptyList()
        val meters = (msg.opt("live_radius_m") as? Number)?.toDouble()?.takeIf { it in choices }
        // Reach is the measured full map, independent of the selected region.
        // Until the next localized frame it can exceed a just-reduced radius.
        reach = if (mode == true && meters != null && msg.optInt("map_points",msg.optInt("points",-1)) != 0)
            (msg.opt("live_reach_m") as? Number)?.toDouble()?.takeIf { it.isFinite() && it >= 0.0 }
            else null
        if (radius != meters || choices != radiusOptions) {
            radiusOptions = choices
            radius = meters
            liveRevision++
        }
        if (radiusSent != null && (meters == null || meters == radiusSent || radiusSent !in choices)) {
            val accepted = meters == radiusSent
            radiusSent = null
            notice = if (!accepted) "电脑未确认实时半径" else "实时半径已设为 $meters 米"
        }
        if (live != mode) {
            if (mode == true) {
                if (live == false) gravityDone = false
                picked = false
            }
            live = mode
            liveRevision++
        }
        if (liveSent != null && (mode == null || mode == liveSent)) {
            liveSent = null
            notice = when (mode) {
                true -> if (meters == null) "实时模式已开启，仅保留最近约 1 秒" else "已开启实时模式，半径 $meters 米"
                false -> "已恢复累积建图，保留当前点"
                null -> "电脑未确认建图模式"
            }
        }
    }

    @Synchronized fun liveRadius(): Double? = radius
    @Synchronized fun liveRadiusOptions(): List<Double> = radiusOptions.toList()
    @Synchronized fun liveReach(): Double? = reach
    @Synchronized fun liveRadiusBusy() = radiusSent != null
    @Synchronized fun setLiveRadius(meters: Double) = setRadiusIfCurrent(meters,liveRevision)

    @Synchronized internal fun setRadiusIfCurrent(meters: Double, revision: Long): Boolean {
        if (revision != liveRevision || !view.ready || radius == null || meters == radius ||
            meters !in radiusOptions || settingsBusy()) return false
        val socket = view.socket ?: return false
        if (socket.queueSize() > 4096L) return false
        val msg = JSONObject().put("type","live_radius").put("radius_m",meters)
        if (!socket.send(msg.toString())) return false
        liveRevision++
        radiusSent = meters
        liveAt = now()
        notice = null
        return true
    }

    @Synchronized fun liveMode(): Boolean? = live
    @Synchronized fun liveBusy() = liveSent != null
    @Synchronized internal fun liveRevision() = liveRevision

    @Synchronized fun setLive(enabled: Boolean) = setLiveIfCurrent(enabled,liveRevision)

    // Confirmation is valid only for the same view connection, mode and map.
    @Synchronized internal fun setLiveIfCurrent(enabled: Boolean, revision: Long): Boolean {
        if (revision != liveRevision || !view.ready || live == null || live == enabled ||
            settingsBusy()) return false
        val socket = view.socket ?: return false
        if (socket.queueSize() > 4096L) return false
        val msg = JSONObject().put("type","live").put("enabled",enabled)
        if (!socket.send(msg.toString())) return false
        liveRevision++
        liveSent = enabled
        liveAt = now()
        notice = null
        return true
    }

    // View commands are per connection. Filters are shared, so read them from
    // server status only and never put a request in the reconnect path.
    @Synchronized fun filter(field: String, value: Double): Boolean {
        if (!view.ready || range == null || settingsBusy()) return false
        when (field) {
            "far_m" -> if (value !in ScanRange.distances) return false
            "radius_m" -> if (value != 0.0 && (value !in ScanRange.radii || !canLock())) return false
            else -> return false
        }
        val socket = view.socket ?: return false
        if (socket.queueSize() > 4096L) return false
        if (dirty && !flushView()) return false
        if (!socket.send(JSONObject().put("type","filter").put(field,value).toString())) return false
        notice = null
        filterSent = field to value
        filterAt = now()
        return true
    }

    @Synchronized fun alignmentText(): String {
        if (!scan.ready) return ""
        val label = when (alignment) {
            "hold" -> when (reason) {
                "dark" -> "光线不足 · 可开补光"
                "texture" -> "纹理不足 · 换个角度"
                "motion" -> "运动过快 · 放慢移动"
                "lost" -> "定位丢失 · 返回已扫区域"
                else -> "定位暂停 · 保留地图"
            }
            "vision" -> "视觉定位$level"
            else -> "等待电脑定位"
        }
        return "$label   匹配 $matches   拒融 $rejected"
    }

    private fun block(problem: ConnectionProblem) {
        disconnect()
        blocked = problem
        if (problem.auth) key = ""
    }

    @Synchronized fun isActive() = active
    @Synchronized fun target() = address
    @Synchronized internal fun failure() = blocked
    @Synchronized fun scanReady() = scan.ready
    @Synchronized fun resetTicket(): Long? = if (scan.ready && !settingsBusy()) scanSerial else null
    @Synchronized fun confirmReset(ticket: Long): Boolean {
        if (ticket != resetTicket()) return false
        command("reset")
        return true
    }
    @Synchronized fun retryText(): String {
        if (!active || scan.ready && view.ready) return ""
        val wait = listOf(scan,view).filter { it.failed && it.socket == null }.minOfOrNull { it.retryAt }
        if (wait != null) return "${((wait-now()+999)/1000).coerceAtLeast(1)} 秒后重试"
        return if (scan.failed || view.failed) "重连中" else "连接中"
    }

    @Synchronized fun retryNow() {
        if (!active) return
        for (channel in listOf(scan,view)) {
            if (channel.ready) continue
            channel.clear()
            channel.restart()
        }
        tick()
    }

    fun connect(host: String, port: Int, code: String) = connect(host,port,code,null)

    @Synchronized fun connect(host: String, port: Int, code: String, onPaired: ((String) -> Unit)?) {
        val target = requireNotNull(lanAddress(host,port))
        require(code.matches(Regex("[a-zA-Z0-9]{8,128}")))
        disconnect()
        if (address != target || key != code) needFreshMap = true
        address = target
        key = code
        pairedOnce = onPaired
        openChannels()
    }

    private fun openChannels() {
        active = true
        scan.restart()
        view.restart()
        tick()
    }

    private fun release() {
        if (scanning()) command("pause")
        active = false
        desired = ""
        scan.clear(graceful = true)
        view.clear(graceful = true)
        scan.label = "离线"
        view.label = "离线"
        points = 0
        count = 0
        fps = 0
    }

    // A backgrounded Activity owns no sockets. Only the same live Activity may
    // resume; explicit disconnect and fatal errors always revoke that intent.
    @Synchronized fun suspendForBackground() {
        if (!active) return
        background = true
        resumeScan = desired == "start" && !resetPending
        release()
    }

    @Synchronized fun resumeForeground(cameraReady: Boolean) {
        if (!background) return
        background = false
        if (resumeScan && cameraReady) desired = "start"
        resumeScan = false
        openChannels()
    }

    @Synchronized fun disconnect() {
        pairedOnce = null
        background = false
        resumeScan = false
        release()
        blocked = null
        error = ""
    }

    @Synchronized fun close() {
        disconnect()
        client.dispatcher.executorService.shutdown()
        client.connectionPool.evictAll()
    }

    private fun beginMap() {
        picked = false
        liveRevision++
        resetSerial++
        epoch++
        lastFrameNs = 0L
        gravityDone = false
        inflight.clear()
        alignment = ""
        level = ""
        frontState = "off"
        imuActive = false
        rejected = 0
        matches = 0
        resetPending = false
        needFreshMap = false
        previousMap = false
    }

    private fun reconcile() {
        if (!scan.ready || pending.isNotEmpty()) return
        if (desired == "start" && needFreshMap && !resetPending) {
            if (previousMap) {
                error = "已有手机地图或其他数据，请先核对地图"
                desired = ""
                return
            }
            // A verified empty server needs only start. Reset is user-only.
            beginMap()
        }
        val cmd = if (resetPending) "reset" else desired
        if (cmd.isEmpty() || cmd == "start" && actual == "scanning" ||
            cmd == "pause" && actual == "paused" || cmd == "stop" && actual == "stopped") return
        pending = cmd
        commandAt = now()
        if (scan.socket?.send(JSONObject().put("type",cmd).toString()) != true) scan.retry("重连中")
    }

    @Synchronized fun command(cmd: String) {
        require(cmd in listOf("start","pause","stop","reset"))
        if (!active) return
        epoch++
        error = ""
        if (cmd == "reset") {
            if (!scan.ready || settingsBusy()) {
                error = "当前无法重置，请在上传就绪后再试"
                return
            }
            resetPending = true
            desired = ""
        } else desired = cmd
        reconcile()
    }

    @Synchronized fun setView(yaw: Float, pitch: Float, zoom: Float, following: Boolean = true) {
        if (follow != following && drag != null) {
            flushView()
            drag = null
        }
        follow = following
        hasView = true
        angle = JSONObject().put("type","view").put("yaw",yaw.toDouble())
            .put("pitch",pitch.coerceIn(-89f,89f).toDouble())
            .put("zoom",zoom.coerceIn(.2f,6f).toDouble())
        dirty = true
    }

    // Only the absolute state lives in angle. A relative gesture is local to this
    // socket and this message, including when the connection fails during send.
    @Synchronized fun changeView(cmd: ViewCommand) {
        setView(cmd.yaw,cmd.pitch,cmd.zoom,cmd.follow)
        if (!viewControls() || cmd.follow) return
        if (cmd.pan == null && cmd.cursor == null && cmd.focus == null && !cmd.fit) return
        if (cmd.fit || cmd.focus != null) {
            drag = null
            sendGesture(cmd)
            return
        }
        // Coalesce touch samples until the next display refresh. The absolute
        // zoom is the newest value, while pan deltas must be added exactly once.
        val prev = drag
        val a = prev?.pan
        val b = cmd.pan
        val pan = when {
            a == null -> b
            b == null -> a
            else -> XY(a.x+b.x,a.y+b.y)
        }
        drag = cmd.copy(pan=pan,cursor=prev?.cursor ?: cmd.cursor?.let {
            if (a == null) it else XY(it.x-a.x,it.y-a.y)
        })
    }

    private fun sendGesture(cmd: ViewCommand) {
        val message = JSONObject().put("type","view").put("camera","orbit")
            .put("yaw",angle.getDouble("yaw")).put("pitch",angle.getDouble("pitch"))
            .put("zoom",angle.getDouble("zoom"))
        fun pair(p: XY, min: Float, max: Float) = JSONArray()
            .put(p.x.coerceIn(min,max).toDouble()).put(p.y.coerceIn(min,max).toDouble())
        if (cmd.fit) {
            message.put("fit",true)
        } else if (cmd.focus != null) {
            message.put("focus",pair(cmd.focus,0f,1f))
        } else {
            cmd.cursor?.let { message.put("cursor",pair(it,0f,1f)) }
            cmd.pan?.let { message.put("pan",pair(it,-2f,2f)) }
        }
        if (view.socket?.send(message.toString()) == true) {
            dirty = false
            if (cmd.fit) picked = false
            if (cmd.focus != null && (range?.visible ?: 0) > 0) picked = true
        }
        else view.retry("视角重连中")
    }

    @Synchronized fun flushView(): Boolean {
        if (!view.ready || !dirty) return false
        val socket = view.socket ?: return false
        if (socket.queueSize() > 4096L) return false
        drag?.let {
            drag = null
            sendGesture(it)
            return !dirty
        }
        if (view.extended) {
            angle.put("camera",if (follow) "follow" else "orbit")
            if (follow) angle.put("pitch",angle.getDouble("pitch").coerceIn(-14.0,60.0))
        } else angle.remove("camera")
        if (socket.send(angle.toString())) dirty = false
        else view.retry("视角重连中")
        return !dirty
    }

    @Synchronized fun tick() {
        val t = now()
        if (t-windowStart >= 1000) {
            fps = (count*1000L/(t-windowStart)).toInt()
            count = 0
            windowStart = t
        }
        if (!active) return
        if (inflight.values.any { t-it > 4000 } || (pending.isNotEmpty() && t-commandAt > 5000))
            scan.retry("响应超时")
        scan.tick(t)
        view.tick(t)
        if (qualitySent != null && t-qualityAt > 4000) {
            qualitySent = null
            notice = "重建档位未确认，请核对电脑状态"
        }
        if (radiusSent != null && t-liveAt > 4000) {
            radiusSent = null
            notice = "实时半径未确认，请核对电脑状态"
        }
        if (liveSent != null && t-liveAt > 4000) {
            liveSent = null
            notice = "模式切换未确认，请查看电脑状态"
        }
        if (filterSent != null && t-filterAt > 4000) {
            filterSent = null
            notice = "范围设置未确认，请查看电脑状态"
        }
        flushView()
    }

    private fun scanning() = actual == "scanning" && desired == "start" && pending.isEmpty() && !resetPending
    @Synchronized fun canChangeLens() = !resumeScan && desired != "start" && !resetPending &&
        pending.isEmpty() && inflight.isEmpty() && actual != "scanning"

    @Synchronized fun ticket(): Long? {
        if (version != 3 || !scan.ready || !view.ready || !view.extended) return null
        val limit = 2
        if (inflight.isNotEmpty() && (now()-inflight.values.first() > 120L ||
                (scan.socket?.queueSize() ?: 0L) > 512*1024L)) return null
        return if (scanning() && inflight.size < limit) epoch else null
    }
    @Synchronized fun wantsPair() = scan.ready && view.ready && scan.pair && view.pair
    @Synchronized fun wantsImu() = scan.ready && view.ready && scan.imu && view.imu
    @Synchronized fun captureText(dual: Boolean): String {
        val state = when {
            !dual -> "后摄 · 单目估计"
            !scan.ready || !view.ready -> "前摄仅本机预览 · 双通道未连接"
            !wantsPair() -> "前摄仅本机预览 · 电脑未启用双摄，请用 3.5 以上服务"
            !scanning() -> "前后双摄已选 · 开始后上传"
            frontState=="calibrating" -> "标定中 · 缓慢转身让前摄看到已扫区域"
            frontState=="fused" -> "前后双摄 · 已合入同一地图"
            frontState=="hold" -> "前摄待定位 · 对准已扫区域"
            else -> "前后双摄 · 等待帧同步"
        }
        return state + if (scanning() && wantsImu())
            (if (imuActive) " · IMU 校正" else " · IMU 等待") else ""
    }
    @Synchronized fun wantsGravity() = scan.ready && gravityEnabled && !gravityDone

    fun send(token: Long, frame: Capture, jpeg: ByteArray) = send(token,frame,jpeg,null)

    internal fun send(token: Long, frame: Capture, jpeg: ByteArray, up: FloatArray?,
                      pair: Long = 0L, front: Encoded? = null, acceleration: Acceleration? = null) {
        val number = synchronized(this) {
            if (ticket() != token || frame.time <= lastFrameNs) return
            ++seq
        }
        // Packet allocation, validation and copies must not block the
        // camera, the gesture thread or the independent JPEG receiver.
        val packet = frame.encode(number,jpeg).toByteString()
        val extra = if (pair>0 && wantsPair() && front!=null && synchronizedPair(frame.time,front.frame.time)
            && front.jpeg.size<=1024*1024-44) {
            front.frame.encode(number,front.jpeg).toByteString().base64()
        } else null
        synchronized(this) {
            if (ticket() != token || number != seq) return
            if (frame.time <= lastFrameNs) return
            // Bind at most one sidecar to the next rear packet. Check negotiation
            // again after encoding, as either socket can reconnect independently.
            val dual = pair>0 && wantsPair()
            val imu = acceleration?.takeIf { wantsImu() && it.time>0 &&
                kotlin.math.abs(it.time-frame.time)<=50_000_000L &&
                it.vector.dot(it.vector) in 9.35f*9.35f..10.25f*10.25f }
            val gravity = up?.takeIf { wantsGravity() && it.size==3 &&
                it.fold(0f) { n,x -> n+x*x } in .95f*.95f..1.05f*1.05f }
            if (dual || imu!=null || gravity!=null) {
                val kind = if (dual || imu!=null) "capture" else "gravity"
                val msg = JSONObject().put("type",kind).put("seq",number.toLong() and 0xffffffffL)
                    .put("time_ns",frame.time)
                if (gravity!=null) msg.put("up",JSONArray(gravity))
                if (dual) {
                    msg.put("pair",pair)
                    if (extra!=null) msg.put("front",extra)
                }
                if (imu!=null) {
                    val v=imu.vector
                    msg.put("imu_time_ns",imu.time).put("accel",JSONArray(floatArrayOf(v.x,v.y,v.z)))
                }
                if (scan.socket?.send(msg.toString()) != true) {
                    scan.retry("发送失败")
                    return
                }
            }
            lastFrameNs = frame.time
            inflight[number] = now()
            if (scan.socket?.send(packet) != true) scan.retry("发送失败")
        }
    }

    @Synchronized fun summary(): String {
        val state = when {
            blocked != null -> blocked!!.label
            error.isNotEmpty() -> error
            resetPending -> "等待重置"
            scanning() -> "采集中"
            desired == "start" -> "等待开始"
            desired == "pause" -> "已暂停"
            desired == "stop" -> "已停止"
            else -> "待机"
        }
        val channels = if (scan.failed && view.failed && scan.label == view.label)
            "上传和模型 · ${scan.label}" else "上传 ${scan.label}    模型 ${view.label}"
        return "$channels\n$state    $fps FPS    RTT $rtt    $points 点"
    }
}
