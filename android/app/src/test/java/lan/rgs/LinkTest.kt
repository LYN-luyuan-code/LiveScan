package lan.rgs

import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okhttp3.mockwebserver.*
import okio.ByteString
import okio.ByteString.Companion.toByteString
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.UUID
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit

class LinkTest {
    private val key = UUID.randomUUID().toString().replace("-","").take(10)
    private val messages = LinkedBlockingQueue<String>()
    private val pictures = LinkedBlockingQueue<ByteString>()
    private var dualOffer = false
    private var viewOffer = false
    private var gravityOffer: Any? = null
    private val order = LinkedBlockingQueue<String>()
    private val packets = LinkedBlockingQueue<ByteString>()
    private val views = LinkedBlockingQueue<String>()
    private val link = Link { pictures.offer(it) }
    @Volatile private var stored = false
    @Volatile private var reject = 0
    @Volatile private var scanReject = 0
    @Volatile private var viewReject = 0
    private val successes = LinkedBlockingQueue<String>()
    @Volatile private var lostReset = false
    @Volatile private var demo = false
    private var port = 0
    @Volatile private var initialView = false
    @Volatile private var offer = "[1,2,3]"
    @Volatile private var controls = false
    @Volatile private var filters = false
    @Volatile private var live: Boolean? = null
    @Volatile private var radius: Double? = null
    @Volatile private var quality: String? = null
    @Volatile private var nextQuality: String? = null
    @Volatile private var voxel = 8.0
    @Volatile private var upload: WebSocket? = null
    @Volatile private var viewer: WebSocket? = null

    private fun status(state: String) = JSONObject().put("type","status").put("version",1)
        .put("source",if (demo) "demo" else if (stored) "phone" else "none").put("frames",if (stored) 1 else 0)
        .put("state",state).apply {
            put("frame_versions",org.json.JSONArray(offer))
            if (dualOffer) put("rig_controls",1).put("imu_controls",1)
            gravityOffer?.let { put("gravity_controls",it) }
            if (stored) put("frame_version",3).put("mode","vision")
            if (controls) put("view_controls",2)
            live?.let { put("live_controls",1).put("live_mode",it) }
            radius?.let { put("live_radius_controls",1).put("live_radius_m",it) }
            quality?.let { put("quality_controls",1).put("quality",it)
                .put("next_quality",nextQuality ?: it).put("voxel_mm",voxel) }
            if (filters) put("filter_controls",1).put("far_m",5).put("radius_m",0)
                .put("points",120).put("map_points",120)
        }.toString()

    private fun socket(scan: Boolean) = object : WebSocketListener() {
        override fun onOpen(webSocket: WebSocket, response: Response) {
            if (scan) upload = webSocket else viewer = webSocket
            val initial=JSONObject(status("idle"))
            if (!scan) {
                initial.put("gravity_controls",1)
                if (!viewOffer) {
                    initial.remove("rig_controls")
                    initial.remove("imu_controls")
                }
            }
            webSocket.send(initial.toString())
            if (!scan) webSocket.send(jpeg().toByteString())
        }
        override fun onMessage(webSocket: WebSocket, text: String) {
            if (!scan) {
                views.add(text)
                return
            }
            val cmd = JSONObject(text).getString("type")
            if (cmd == "gravity" || cmd == "capture") {
                order.add(text)
                return
            }
            messages.add(cmd)
            if (cmd == "reset" && lostReset) {
                webSocket.close(1000,null)
                return
            }
            if (cmd == "reset") stored = false
            webSocket.send(status(mapOf("reset" to "idle","pause" to "paused",
                "stop" to "stopped","start" to "scanning").getValue(cmd)))
        }
        override fun onMessage(webSocket: WebSocket, bytes: ByteString) {
            stored = true
            order.add("binary")
            packets.add(bytes)
        }
        override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
            webSocket.close(1000,null)
        }
    }

    private fun withServer(test: () -> Unit) {
        MockWebServer().use { server ->
            server.dispatcher = object : Dispatcher() {
                override fun dispatch(request: RecordedRequest): MockResponse {
                    val blocked = if (request.path == "/ws/scan") scanReject else viewReject
                    if (blocked != 0) return MockResponse().setResponseCode(blocked)
                    val status = reject
                    if (status != 0) return MockResponse().setResponseCode(status)
                    if (request.getHeader("X-Scan-Key") != key ||
                        request.getHeader("Sec-WebSocket-Extensions") != null ||
                        request.path !in listOf("/ws/view","/ws/scan")) return MockResponse().setResponseCode(401)
                    return MockResponse().withWebSocketUpgrade(socket(request.path == "/ws/scan"))
                }
            }
            server.start(java.net.InetAddress.getByName("127.0.0.1"),0)
            try {
                port = server.port
                if (initialView) link.setView(0f,0f,1.4f)
                link.connect("127.0.0.1",port,key) { successes.offer(it) }
                test()
            } finally {
                link.close()
            }
        }
    }

    private fun until(condition: () -> Boolean) {
        repeat(300) {
            link.tick()
            if (condition()) return
            Thread.sleep(15)
        }
        fail(link.summary())
    }

    @Test fun dualWebSocketAndReconnect() = withServer {
        link.command("start")
        until { link.ticket() != null && pictures.isNotEmpty() }
        assertEquals("start",messages.poll())
        assertArrayEquals(jpeg(),pictures.poll()!!.toByteArray())
        link.setView(16f,110f,9f)
        until { views.isNotEmpty() }
        val camera = JSONObject(views.poll()!!)
        assertEquals("view",camera.getString("type"))
        assertEquals("follow",camera.getString("camera"))
        assertEquals(3,link.frameVersion())
        assertEquals(60,camera.getInt("pitch"))
        assertEquals(6,camera.getInt("zoom"))
        val token = link.ticket()!!
        link.send(token,sample(2),jpeg())
        val data = packets.poll(3,TimeUnit.SECONDS)!!.toByteArray()
        val seq = ByteBuffer.wrap(data).order(ByteOrder.LITTLE_ENDIAN).getInt(4)
        assertArrayEquals(sample(2).encode(1,jpeg()),data)
        upload!!.send(JSONObject().put("type","ack").put("seq",seq).toString())
        until { link.ticket() != null }
        link.send(token,sample(3),jpeg())
        assertNotNull(packets.poll(3,TimeUnit.SECONDS))
        upload!!.send(JSONObject().put("type","error").put("message","test").toString())
        until { link.ticket() != null }
        val old = upload!!
        old.close(1000,null)
        until { upload !== old && link.ticket() != null }
        assertEquals("start",messages.poll())
        link.send(token,sample(2),jpeg())
        assertNull(packets.poll(100,TimeUnit.MILLISECONDS))
        link.command("pause")
        assertNull(link.ticket())
        link.command("stop")
        assertEquals("pause",messages.poll(3,TimeUnit.SECONDS))
        assertEquals("stop",messages.poll(3,TimeUnit.SECONDS))
        link.command("reset")
        assertEquals("reset",messages.poll(3,TimeUnit.SECONDS))
        until { link.summary().contains("待机") }
    }

    @Test fun existingMapNeedsExplicitReset() {
        stored = true
        withServer {
            link.command("start")
            until { link.summary().contains("已有手机地图") }
            assertNull(messages.poll())
            link.command("reset")
            link.command("start")
            until { link.ticket() != null }
            assertEquals("reset",messages.poll())
            assertEquals("start",messages.poll())
        }
    }

    @Test fun privateTargetOnly() {
        assertThrows(IllegalArgumentException::class.java) { link.connect("1.1.1.1",8765,key) }
        assertThrows(IllegalArgumentException::class.java) { link.connect("10.0.0.1/path",8765,key) }
    }

    private fun nextView(): JSONObject {
        until { views.isNotEmpty() }
        return JSONObject(views.remove())
    }

    @Test fun controlsAreOneShotAndNeverReplayed() {
        initialView = true
        controls = true
        withServer {
            assertEquals("follow",nextView().getString("camera"))
            assertTrue(link.viewControls())
            val free = ViewCommand(-15f,13f,2f,false)
            link.changeView(free.copy(cursor=XY(.25f,.5f),pan=XY(.5f,-.25f)))
            val move = nextView()
            assertEquals("orbit",move.getString("camera"))
            assertEquals(.25,move.getJSONArray("cursor").getDouble(0),.0001)
            assertEquals(-.25,move.getJSONArray("pan").getDouble(1),.0001)
            link.changeView(free.copy(focus=XY(.25f,.75f)))
            val focus = nextView()
            assertFalse(focus.has("pan"))
            assertFalse(focus.has("cursor"))
            assertEquals(.75,focus.getJSONArray("focus").getDouble(1),.0001)
            val old = viewer!!
            old.close(1000,null)
            until { viewer !== old }
            val restored = nextView()
            assertEquals(-15,restored.getInt("yaw"))
            assertEquals(2,restored.getInt("zoom"))
            assertFalse(restored.has("focus"))
            link.changeView(ViewCommand(follow=false,fit=true))
            assertTrue(nextView().getBoolean("fit"))
            link.changeView(ViewCommand(pan=XY(1f,0f),fit=true))
            val follow = nextView()
            assertEquals("follow",follow.getString("camera"))
            assertFalse(follow.has("pan") || follow.has("fit"))
            link.tick()
            assertNull(views.poll(120,TimeUnit.MILLISECONDS))
        }
    }

    @Test fun missingViewControlsKeepsAbsoluteViewOnly() {
        initialView = true
        withServer {
            nextView()
            assertFalse(link.viewControls())
            link.changeView(ViewCommand(8f,4f,2f,false,pan=XY(.2f,.1f),cursor=XY(.4f,.6f)))
            val msg = nextView()
            assertEquals("orbit",msg.getString("camera"))
            assertEquals(2,msg.getInt("zoom"))
            assertFalse(msg.has("cursor") || msg.has("pan"))
        }
    }

    @Test fun filterCapabilityRequiredAndGesturesCoalesced() {
        initialView = true
        controls = true
        withServer {
            nextView()
            assertNull(link.scanRange())
            assertFalse(link.filter("far_m",1.5))
            val free = ViewCommand(follow=false)
            link.changeView(free.copy(pan=XY(.1f,.2f),cursor=XY(.6f,.4f),zoom=1.5f))
            link.changeView(free.copy(pan=XY(.2f,-.1f),cursor=XY(.7f,.6f),zoom=1.6f))
            assertTrue(link.flushView())
            val move = nextView()
            assertEquals(.3,move.getJSONArray("pan").getDouble(0),.0001)
            assertEquals(.1,move.getJSONArray("pan").getDouble(1),.0001)
            assertEquals(.6,move.getJSONArray("cursor").getDouble(0),.0001)
            assertEquals(1.6,move.getDouble("zoom"),.0001)
            assertNull(views.poll(100,TimeUnit.MILLISECONDS))
        }
    }

    @Test fun rangeConfirmedOnlyByStatusAndNoReplay() {
        initialView = true
        controls = true
        filters = true
        withServer {
            nextView()
            val ws = viewer!!
            assertEquals(ScanRange(5.0,0.0,120,120),link.scanRange())
            assertFalse(link.filter("far_m",1.0))
            assertFalse(link.filter("radius_m",.5))
            assertTrue(link.filter("far_m",1.5))
            assertFalse(link.filter("far_m",8.0))
            val far = nextView()
            assertEquals("filter",far.getString("type"))
            assertEquals(2,far.length())
            assertEquals(1.5,far.getDouble("far_m"),0.0)
            assertEquals(5.0,link.scanRange()!!.far,0.0)
            fun report(radius: Double, count: Int) {
                ws.send(JSONObject(status("idle")).put("far_m",1.5).put("radius_m",radius)
                    .put("points",count).toString())
                until { link.scanRange() == ScanRange(1.5,radius,count,120) }
            }
            report(0.0,120)
            assertFalse(link.filterBusy())
            assertNotNull(link.takeNotice())
            val free = ViewCommand(follow=false)
            link.changeView(free)
            assertFalse(link.canLock())
            link.changeView(free.copy(focus=XY(.5f,.5f)))
            assertTrue(nextView().has("focus"))
            assertTrue(link.canLock())
            assertFalse(link.filter("radius_m",.75))
            assertTrue(link.filter("radius_m",.5))
            val radius = nextView()
            assertEquals(2,radius.length())
            assertEquals(.5,radius.getDouble("radius_m"),0.0)
            report(.5,18)
            link.changeView(ViewCommand())
            assertFalse(link.canLock())
            assertTrue(link.filter("radius_m",0.0))
            assertEquals("follow",nextView().getString("camera"))
            assertEquals(0.0,nextView().getDouble("radius_m"),0.0)
            report(0.0,120)
            assertTrue(link.filter("far_m",3.0))
            nextView()
            ws.send(JSONObject().put("type","error").put("message","范围未生效").toString())
            until { !link.filterBusy() }
            assertEquals("范围未生效",link.takeNotice())
            assertEquals(1.5,link.scanRange()!!.far,0.0)
            assertTrue(link.filter("far_m",8.0))
            nextView()
            ws.close(1000,null)
            until { viewer !== ws && link.scanRange() != null }
            assertEquals(5.0,link.scanRange()!!.far,0.0)
            assertEquals("view",nextView().getString("type"))
            assertNull(views.poll(120,TimeUnit.MILLISECONDS))
        }
    }

    @Test fun visionFeedbackReconnectAndReset() {
        initialView = true
        withServer {
            link.command("start")
            until { link.ticket() != null && views.isNotEmpty() }
            assertEquals("start",messages.poll())
            val generation = link.mapGeneration()
            assertEquals(3,link.frameVersion())
            assertEquals("follow",JSONObject(views.poll()!!).getString("camera"))
            link.setView(25f,4f,2f,false)
            until { views.isNotEmpty() }
            assertEquals("orbit",JSONObject(views.poll()!!).getString("camera"))
            val token = link.ticket()!!
            val f = sample()
            link.send(token,f,jpeg())
            link.send(token,f.copy(time=f.time+1),jpeg())
            assertNull(link.ticket())
            assertArrayEquals(f.encode(1,jpeg()),packets.poll(3,TimeUnit.SECONDS)!!.toByteArray())
            assertNotNull(packets.poll(3,TimeUnit.SECONDS))
            val old = upload!!
            old.send(JSONObject().put("type","ack").put("seq",1).put("alignment","hold")
                .put("matches",8).put("reason","motion").toString())
            until { link.ticket() != null && link.alignmentText().contains("运动过快") }
            assertTrue(link.alignmentText().contains("匹配 8"))
            old.close(1000,null)
            until { upload !== old && link.ticket() != null }
            assertEquals("start",messages.poll())
            assertEquals(generation,link.mapGeneration())
            val other = f.copy(time=f.time+2)
            link.send(link.ticket()!!,f,jpeg())
            assertNull(packets.poll(100,TimeUnit.MILLISECONDS))
            link.command("reset")
            link.command("start")
            until { link.ticket() != null && link.mapGeneration() != generation }
            link.send(link.ticket()!!,other,jpeg())
            assertNotNull(packets.poll(3,TimeUnit.SECONDS))
        }
    }

    @Test fun wrongPairingUnlocksInputAndAllowsCorrection() {
        reject = 401
        withServer {
            until { !link.isActive() }
            assertTrue(link.failure()!!.auth)
            assertTrue(link.summary().contains("401"))
            assertFalse(link.summary().contains(key))
            assertEquals("127.0.0.1:$port",link.target())
            link.suspendForBackground()
            link.resumeForeground(true)
            assertFalse(link.isActive())
            reject = 0
            link.connect("127.0.0.1",port,key)
            until { link.scanReady() && link.viewSupport() != null }
            assertNull(link.failure())
            assertEquals("",link.retryText())
        }
    }

    @Test fun retryAndExplicitDisconnect() {
        reject = 409
        withServer {
            until { link.summary().contains("409") }
            assertTrue(link.retryText().isNotEmpty())
            reject = 0
            link.retryNow()
            until { link.scanReady() && link.viewSupport() != null }
            link.disconnect()
            link.suspendForBackground()
            link.resumeForeground(true)
            link.retryNow()
            link.tick()
            assertFalse(link.isActive())
            assertFalse(link.scanReady())
            assertEquals("",link.retryText())
            assertTrue(messages.isEmpty())
        }
    }

    @Test fun foregroundKeepsSameMapAndRespectsPause() = withServer {
        link.command("start")
        until { link.ticket() != null }
        assertEquals("start",messages.poll())
        link.send(link.ticket()!!,sample(2),jpeg())
        assertNotNull(packets.poll(3,TimeUnit.SECONDS))
        val generation = link.mapGeneration()
        link.suspendForBackground()
        assertNull(link.ticket())
        assertEquals("pause",messages.poll(3,TimeUnit.SECONDS))
        link.resumeForeground(true)
        until { link.ticket() != null && link.viewSupport() != null }
        assertEquals("start",messages.poll())
        assertEquals(generation,link.mapGeneration())
        link.command("pause")
        assertEquals("pause",messages.poll(3,TimeUnit.SECONDS))
        link.suspendForBackground()
        link.resumeForeground(true)
        until { link.scanReady() && link.viewSupport() != null }
        assertNull(link.ticket())
        assertTrue(messages.isEmpty())
    }

    @Test fun resetIsNeverAutomaticOrReplayed() {
        demo = true
        lostReset = true
        withServer {
            link.command("start")
            until { link.scanReady() }
            assertTrue(messages.isEmpty())
            val old = upload
            val ticket = link.resetTicket()!!
            assertTrue(link.confirmReset(ticket))
            assertEquals("reset",messages.poll(3,TimeUnit.SECONDS))
            until { !link.scanReady() }
            link.command("reset")
            until { link.scanReady() && upload !== old }
            assertFalse(link.confirmReset(ticket))
            assertTrue(messages.isEmpty())
            assertNull(link.ticket())
        }
    }

    @Test fun diagnosticsAreSpecificAndDoNotEchoSecrets() {
        fun label(t: Throwable, http: Int? = null): String {
            val s = connectionProblem(http,t).label
            assertFalse(s.contains(key))
            return s
        }
        assertTrue(label(java.net.ConnectException("failed $key").apply {
            initCause(java.net.SocketException("EACCES"))
        }).contains("权限"))
        assertTrue(label(java.net.SocketException("EPERM $key")).contains("权限"))
        assertTrue(label(java.net.ConnectException("ECONNREFUSED $key")).contains("拒绝"))
        assertTrue(label(java.net.ConnectException("ETIMEDOUT $key")).contains("超时"))
        assertTrue(label(java.net.SocketTimeoutException(key)).contains("超时"))
        assertTrue(label(java.net.SocketException("ENETUNREACH $key")).contains("不可达"))
        assertTrue(label(java.io.EOFException(key),101).contains("网络中断"))
        for (status in listOf(200,301,401,403,404,409,500,503))
            assertTrue(label(java.net.ProtocolException(key),status).contains("HTTP $status"))
        assertEquals("192.168.1.35:8765",lanAddress("192.168.1.035",8765))
        assertNull(lanAddress("192.168.1.35:$key",8765))
        assertNull(lanAddress("192.168.1.35",65536))
    }

    @Test fun responseTextCannotExposeCredentials() = withServer {
        until { link.viewSupport() != null }
        viewer!!.send(JSONObject().put("type","error").put("message","rejected $key").toString())
        var text: String? = null
        until { text = link.takeNotice(); text != null }
        assertFalse(text!!.contains(key))
    }

    @Test fun liveRequiresCapabilityAndBooleanMode() = withServer {
        until { link.viewSupport() != null }
        assertNull(link.liveMode())
        assertFalse(link.setLive(true))
        val ws = viewer!!
        ws.send(JSONObject(status("idle")).put("live_controls",1).put("live_mode","true").toString())
        ws.send(JSONObject(status("idle")).put("live_controls","1").put("live_mode",true).toString())
        ws.send(JSONObject(status("idle")).put("live_mode",true).toString())
        ws.send(jpeg().toByteString())
        until { pictures.size >= 2 }
        assertNull(link.liveMode())
        assertFalse(link.setLive(true))
        assertTrue(views.isEmpty())
    }

    @Test fun switchBothWaysWithoutResetOrRestart() {
        live = false
        initialView = true
        withServer {
            link.command("start")
            until { link.ticket() != null && link.liveMode() == false }
            assertEquals("start",messages.remove())
            assertEquals("view",nextView().getString("type"))
            val generation = link.mapGeneration()
            val token = link.ticket()!!
            link.send(token,sample(),jpeg())
            assertNotNull(packets.poll(3,TimeUnit.SECONDS))
            upload!!.send(JSONObject().put("type","ack").put("seq",1).toString())
            val ws = viewer!!
            for (enabled in listOf(true,false)) {
                assertFalse(link.setLive(!enabled))
                assertTrue(link.setLive(enabled))
                assertTrue(link.liveBusy())
                assertEquals(!enabled,link.liveMode())
                assertFalse(link.setLive(enabled))
                assertFalse(link.setLive(!enabled))
                val request = nextView()
                assertEquals(2,request.length())
                assertEquals("live",request.getString("type"))
                assertEquals(enabled,request.get("enabled"))
                // A periodic status can have been sent just before the request.
                val count = pictures.size
                ws.send(status("scanning"))
                ws.send(jpeg().toByteString())
                until { pictures.size > count }
                assertTrue(link.liveBusy())
                live = enabled
                ws.send(status("scanning"))
                until { !link.liveBusy() && link.liveMode() == enabled }
                assertNotNull(link.takeNotice())
                assertEquals(generation,link.mapGeneration())
                assertEquals(token,link.ticket())
                assertFalse(link.setLive(enabled))
                assertNull(views.poll(80,TimeUnit.MILLISECONDS))
                assertTrue(messages.isEmpty())
            }
        }
    }

    @Test fun desktopSwitchUpdatesModeAndInvalidatesConfirmationAndPick() {
        initialView = true
        controls = true
        filters = true
        live = false
        withServer {
            nextView()
            val revision = link.liveRevision()
            link.changeView(ViewCommand(follow=false,focus=XY(.5f,.5f)))
            assertTrue(nextView().has("focus"))
            assertTrue(link.canLock())
            val ws = viewer!!
            live = true
            ws.send(status("idle"))
            until { link.liveMode() == true }
            assertFalse(link.canLock())
            live = false
            ws.send(status("idle"))
            until { link.liveMode() == false }
            assertFalse(link.setLiveIfCurrent(true,revision))
            assertTrue(views.isEmpty())
            assertTrue(messages.isEmpty())
        }
    }

    @Test fun liveNotReplayedAfterViewReconnect() {
        live = false
        withServer {
            until { link.liveMode() == false }
            assertTrue(link.setLive(true))
            assertEquals("live",nextView().getString("type"))
            val old = viewer!!
            val revision = link.liveRevision()
            old.close(1000,null)
            until { viewer !== old && link.liveMode() == false }
            assertFalse(link.liveBusy())
            assertFalse(link.setLiveIfCurrent(true,revision))
            assertNull(views.poll(200,TimeUnit.MILLISECONDS))
            assertTrue(messages.isEmpty())
        }
    }

    @Test fun failedSwitchKeepsStatusAndDoesNotReplay() {
        live = true
        filters = true
        withServer {
            until { link.liveMode() == true && link.scanReady() }
            assertTrue(link.setLive(false))
            assertEquals(false,nextView().get("enabled"))
            assertFalse(link.filter("far_m",1.5))
            assertNull(link.resetTicket())
            viewer!!.send(JSONObject().put("type","error").put("message","rejected").toString())
            until { !link.liveBusy() }
            assertEquals(true,link.liveMode())
            assertNotNull(link.takeNotice())
            assertTrue(link.filter("far_m",1.5))
            assertEquals("filter",nextView().getString("type"))
            assertFalse(link.setLive(false))
            assertNull(views.poll(100,TimeUnit.MILLISECONDS))
            assertTrue(messages.isEmpty())
        }
    }

    @Test fun unconfirmedLiveTimesOutOnlyOnce() {
        live = false
        withServer {
            until { link.liveMode() == false }
            assertTrue(link.setLive(true))
            assertEquals("live",nextView().getString("type"))
            until { !link.liveBusy() }
            assertTrue(link.takeNotice()!!.contains("未确认"))
            assertEquals(false,link.liveMode())
            assertTrue(views.isEmpty())
            assertTrue(messages.isEmpty())
        }
    }

    @Test fun legacyAndInvalidRadiusAreNotSettable() {
        live = false
        withServer {
            until { link.liveMode() == false }
            assertNull(link.liveRadius())
            assertFalse(link.setLiveRadius(3.0))
            val ws = viewer!!
            for (bad in listOf("3",4.0,0,true))
                ws.send(JSONObject(status("idle")).put("live_radius_controls",1).put("live_radius_m",bad).toString())
            ws.send(JSONObject(status("idle")).put("live_radius_controls","1").put("live_radius_m",3).toString())
            ws.send(jpeg().toByteString())
            until { pictures.size >= 2 }
            assertNull(link.liveRadius())
            assertFalse(link.setLiveRadius(1.0))
            assertTrue(views.isEmpty())
            assertTrue(link.setLive(true))
            assertEquals("live",nextView().get("type"))
        }
    }

    @Test fun radiusPresetsSeparateFromRegionAndCaptureDistance() {
        live = false
        radius = 3.0
        filters = true
        withServer {
            until { link.liveRadius() == 3.0 && link.scanReady() }
            for (bad in listOf(Double.NaN,Double.POSITIVE_INFINITY,0.0,3.0,4.0,1.01))
                assertFalse(link.setLiveRadius(bad))
            for (value in listOf(1.0,1.5,2.0,3.0,5.0,8.0)) {
                assertTrue(link.setLiveRadius(value))
                assertEquals(radius,link.liveRadius())
                assertTrue(link.liveRadiusBusy())
                assertFalse(link.setLiveRadius(value))
                assertFalse(link.setLive(true))
                assertFalse(link.filter("far_m",1.5))
                assertNull(link.resetTicket())
                val msg = nextView()
                assertEquals(2,msg.length())
                assertEquals("live_radius",msg.getString("type"))
                assertEquals(value,msg.getDouble("radius_m"),0.0)
                radius = value
                viewer!!.send(status("idle"))
                until { !link.liveRadiusBusy() && link.liveRadius() == value }
                assertEquals(false,link.liveMode())
                assertEquals(ScanRange(5.0,0.0,120,120),link.scanRange())
            }
            assertTrue(messages.isEmpty())
            assertTrue(views.isEmpty())
        }
    }

    @Test fun radiusDesktopChangesAndConnectionInvalidateConfirmations() {
        live = true
        radius = 3.0
        withServer {
            until { link.liveRadius() == 3.0 }
            val rev = link.liveRevision()
            radius = 5.0
            val old = viewer!!
            old.send(status("idle"))
            until { link.liveRadius() == 5.0 }
            assertFalse(link.setRadiusIfCurrent(1.0,rev))
            assertTrue(link.setLiveRadius(1.0))
            assertEquals("live_radius",nextView().get("type"))
            old.send(JSONObject().put("type","error").put("message","test").toString())
            until { !link.liveRadiusBusy() }
            assertEquals(5.0,link.liveRadius())
            assertNotNull(link.takeNotice())
            assertTrue(link.setLiveRadius(1.5))
            assertEquals("live_radius",nextView().get("type"))
            val ticket = link.liveRevision()
            old.close(1000,null)
            until { viewer !== old && link.liveRadius() == 5.0 }
            assertFalse(link.liveRadiusBusy())
            assertFalse(link.setRadiusIfCurrent(1.5,ticket))
            assertNull(views.poll(200,TimeUnit.MILLISECONDS))
            assertTrue(messages.isEmpty())
        }
    }

    @Test fun onlySimultaneousReadyPairTriggersOnce() {
        scanReject = 409
        withServer {
            until { link.viewSupport() != null && link.summary().contains("409") }
            assertTrue(successes.isEmpty())
            scanReject = 0
            link.retryNow()
            until { successes.isNotEmpty() }
            assertEquals("127.0.0.1:$port",successes.remove())
            val old = viewer!!
            old.send(status("idle"))
            upload!!.send(status("idle"))
            old.close(1000,null)
            until { viewer !== old && link.viewSupport() != null }
            link.suspendForBackground()
            link.resumeForeground(false)
            until { link.scanReady() && link.viewSupport() != null }
            assertTrue(successes.isEmpty())
            assertTrue(messages.isEmpty())
            assertTrue(packets.isEmpty())
        }
    }

    @Test fun partialDisconnectDoesNotLeakCallbackIntoLaterAttempt() {
        viewReject = 503
        withServer {
            until { link.scanReady() && link.summary().contains("503") }
            link.disconnect()
            assertTrue(successes.isEmpty())
            viewReject = 0
            val later = LinkedBlockingQueue<String>()
            link.connect("127.0.0.1",port,key) { later.offer(it) }
            until { later.isNotEmpty() }
            assertEquals("127.0.0.1:$port",later.remove())
            assertTrue(successes.isEmpty())
            assertTrue(messages.isEmpty())
        }
    }

    @Test fun rejectedPairingDoesNotSaveAndStorageFailureDoesNotDisconnect() {
        viewReject = 401
        withServer {
            until { !link.isActive() }
            assertTrue(successes.isEmpty())
            viewReject = 0
            link.connect("127.0.0.1",port,key) {
                successes.offer(it)
                throw java.io.IOException()
            }
            until { successes.isNotEmpty() }
            assertEquals("127.0.0.1:$port",successes.remove())
            assertTrue(link.scanReady())
            assertNotNull(link.viewSupport())
            link.command("start")
            until { link.ticket() != null }
            assertEquals("start",messages.remove())
            assertTrue(successes.isEmpty())
        }
    }

    @Test fun followDragStaysRelativeAndNeverSendsOrbitCommands() {
        initialView = true
        controls = true
        withServer {
            nextView()
            val gesture = ViewCommand(-32f,80f,2f,true,pan=XY(.5f,.2f),cursor=XY(.1f,.5f),
                focus=XY(.5f,.5f),fit=true)
            link.changeView(gesture)
            val view = nextView()
            assertEquals("follow",view.getString("camera"))
            assertEquals(-32,view.getInt("yaw"))
            assertEquals(60,view.getInt("pitch"))
            assertEquals(2,view.getInt("zoom"))
            assertEquals(5,view.length())
            link.changeView(gesture.copy(pitch=-70f))
            assertEquals(-14,nextView().getInt("pitch"))
            link.setView(40f,-70f,1f,false)
            assertEquals(-70,nextView().getInt("pitch"))
            assertTrue(messages.isEmpty())
        }
    }

    @Test fun extendedRadiusOptionsAreNegotiatedNotAssumed() {
        live = false
        radius = 3.0
        filters = true
        withServer {
            until { link.liveRadius() == 3.0 }
            val six = listOf(1.0,1.5,2.0,3.0,5.0,8.0)
            val eight = six + listOf(12.0,16.0)
            assertEquals(six,link.liveRadiusOptions())
            assertFalse(link.setLiveRadius(12.0))
            assertNull(link.liveReach())
            val ws = viewer!!
            fun report(meters: Double, options: List<*>) {
                radius = meters
                ws.send(JSONObject(status("idle")).put("live_radius_options_m",org.json.JSONArray(options))
                    .put("live_reach_m",1.0).toString())
                until { link.liveRadius() == meters && !link.liveRadiusBusy() }
            }
            report(5.0,eight)
            assertEquals(eight,link.liveRadiusOptions())
            assertNull(link.liveReach())
            assertTrue(views.isEmpty())
            for (m in listOf(12.0,16.0)) {
                assertTrue(link.setLiveRadius(m))
                val command = nextView()
                assertEquals("live_radius",command.getString("type"))
                assertEquals(m,command.getDouble("radius_m"),0.0)
                report(m,eight)
                assertEquals(5.0,link.scanRange()!!.far,0.0)
            }
            val revision = link.liveRevision()
            report(8.0,listOf(8,5,5,1,2.75,"12",false,17))
            assertEquals(listOf(1.0,5.0,8.0),link.liveRadiusOptions())
            assertFalse(link.setRadiusIfCurrent(5.0,revision))
            assertFalse(link.setLiveRadius(12.0))
            assertFalse(link.setLiveRadius(3.0))
            ws.close(1000,null)
            until { viewer !== ws && link.liveRadius() == 8.0 }
            assertEquals(six,link.liveRadiusOptions())
            assertTrue(views.isEmpty())
        }
    }

    @Test fun reachIsReadOnlyAndDoesNotInvalidateOpenSelection() {
        live = true
        radius = 5.0
        filters = true
        withServer {
            until { link.liveRadius() == 5.0 }
            val ws = viewer!!
            fun report(meters: Any, count: Int = 120) {
                ws.send(JSONObject(status("scanning"))
                    .put("live_radius_options_m",org.json.JSONArray("[1,1.5,2,3,5,8,12,16]"))
                    .put("live_reach_m",meters).put("points",0).put("map_points",count).toString())
            }
            report(4.875)
            until { link.liveReach() == 4.875 }
            val revision = link.liveRevision()
            report(4.90)
            until { link.liveReach() == 4.90 }
            assertEquals(revision,link.liveRevision())
            assertTrue(link.setRadiusIfCurrent(2.0,revision))
            nextView()
            radius = 2.0
            report(4.90)
            until { link.liveRadius() == 2.0 }
            assertEquals(4.90,link.liveReach())
            report(1.75)
            until { link.liveReach() == 1.75 }
            report(1.75,0)
            until { link.liveReach() == null }
            for (invalid in listOf("4.5",JSONObject.NULL,-1.0)) {
                report(1.0)
                until { link.liveReach() == 1.0 }
                report(invalid)
                until { link.liveReach() == null }
            }
            report(1.5)
            until { link.liveReach() == 1.5 }
            link.disconnect()
            assertNull(link.liveReach())
            assertTrue(link.liveRadiusOptions().isEmpty())
            assertTrue(views.isEmpty())
            assertTrue(messages.isEmpty())
        }
    }

    @Test fun qualityRequiresSupportedStatus() = withServer {
        until { link.viewSupport() != null }
        assertNull(link.quality())
        assertNull(link.nextQuality())
        assertFalse(link.setQuality("high"))
        val ws = viewer!!
        val unsupported = JSONObject(status("idle")).put("quality","balanced").put("next_quality","high")
        ws.send(unsupported.toString())
        ws.send(unsupported.put("quality_controls","1").toString())
        ws.send(unsupported.put("quality_controls",1).put("next_quality","custom").toString())
        ws.send(jpeg().toByteString())
        until { pictures.size >= 2 }
        assertNull(link.quality())
        assertNull(link.nextQuality())
        assertFalse(link.setQuality("ultra"))
        assertTrue(views.isEmpty())
        assertTrue(messages.isEmpty())
    }

    private fun requestQuality(preset: String) {
        assertTrue(link.setQuality(preset))
        assertTrue(link.qualityBusy())
        assertFalse(link.setQuality(preset))
        val cmd = nextView()
        assertEquals(2,cmd.length())
        assertEquals("quality",cmd.getString("type"))
        assertEquals(preset,cmd.getString("preset"))
    }

    @Test fun emptyMapAppliesAllFourQualitiesAndReportsActualVoxelSize() {
        quality = "balanced"
        withServer {
            until { link.quality() == "balanced" }
            assertEquals(8.0,link.voxelMm())
            for (bad in listOf("balanced","HIGH","unknown","高清","", "high "))
                assertFalse(link.setQuality(bad))
            for ((preset,mm) in listOf("fast" to 12.0,"high" to 5.0,"ultra" to 3.0,"balanced" to 8.0)) {
                requestQuality(preset)
                assertEquals(quality,link.quality())
                assertEquals(quality,link.nextQuality())
                quality = preset
                voxel = mm
                viewer!!.send(status("idle"))
                until { !link.qualityBusy() && link.quality() == preset }
                assertEquals(preset,link.nextQuality())
                assertEquals(mm,link.voxelMm())
                assertNotNull(link.takeNotice())
            }
            voxel = 10.25
            viewer!!.send(status("idle"))
            until { link.voxelMm() == 10.25 }
            assertEquals("balanced",link.quality())
            assertTrue(messages.isEmpty())
            assertTrue(views.isEmpty())
        }
    }

    @Test fun nonemptyQualityStaysPendingUntilManualNewMapAndCanBeCancelled() {
        quality = "balanced"
        filters = true
        live = false
        radius = 5.0
        withServer {
            until { link.quality() != null && link.scanReady() }
            val ws = viewer!!
            val generation = link.mapGeneration()
            requestQuality("ultra")
            assertFalse(link.filter("far_m",1.5))
            assertFalse(link.setLive(true))
            assertFalse(link.setLiveRadius(3.0))
            assertNull(link.resetTicket())
            ws.send(status("paused"))
            nextQuality = "ultra"
            ws.send(status("paused"))
            until { !link.qualityBusy() && link.nextQuality() == "ultra" }
            assertEquals("balanced",link.quality())
            assertEquals(8.0,link.voxelMm())
            assertFalse(link.setQuality("ultra"))
            requestQuality("balanced")
            nextQuality = "balanced"
            ws.send(status("paused"))
            until { !link.qualityBusy() && link.nextQuality() == "balanced" }
            nextQuality = "high"
            ws.send(status("paused"))
            until { link.nextQuality() == "high" }
            assertEquals("balanced",link.quality())
            assertEquals(generation,link.mapGeneration())
            assertTrue(messages.isEmpty())
            assertTrue(views.isEmpty())
            quality = "high"
            voxel = 5.0
            filters = false
            ws.send(status("idle"))
            until { link.quality() == "high" }
            assertEquals(5.0,link.voxelMm())
            assertTrue(messages.isEmpty())
        }
    }

    @Test fun qualityErrorAndReconnectNeverReplay() {
        quality = "high"
        voxel = 5.0
        withServer {
            until { link.quality() == "high" }
            requestQuality("fast")
            val old = viewer!!
            old.send(JSONObject().put("type","error").put("message","rejected").toString())
            until { !link.qualityBusy() }
            assertEquals("high",link.nextQuality())
            assertNotNull(link.takeNotice())
            requestQuality("ultra")
            old.close(1000,null)
            until { viewer !== old && link.quality() == "high" }
            assertFalse(link.qualityBusy())
            assertEquals("high",link.nextQuality())
            assertNull(views.poll(150,TimeUnit.MILLISECONDS))
            assertTrue(messages.isEmpty())
            link.disconnect()
            assertNull(link.quality())
            assertNull(link.nextQuality())
            assertNull(link.voxelMm())
        }
    }

    @Test fun qualityDoesNotGuessFromVisiblePointsOrReplayAfterTimeout() {
        quality = "balanced"
        filters = true
        withServer {
            until { link.quality() == "balanced" }
            val ws = viewer!!
            ws.send(JSONObject(status("idle")).put("source","loading").toString())
            ws.send(jpeg().toByteString())
            until { pictures.size >= 2 }
            assertFalse(link.setQuality("ultra"))
            ws.send(JSONObject(status("paused")).put("points",0).put("map_points",120).toString())
            until { link.scanRange()?.visible == 0 }
            requestQuality("high")
            val stop = System.nanoTime() + TimeUnit.SECONDS.toNanos(6)
            while (link.qualityBusy() && System.nanoTime() < stop) {
                link.tick()
                Thread.sleep(25)
            }
            assertFalse(link.qualityBusy())
            assertNotNull(link.takeNotice())
            assertEquals("balanced",link.quality())
            assertEquals("balanced",link.nextQuality())
            assertTrue(views.isEmpty())
            assertTrue(messages.isEmpty())
        }
    }

    @Test fun legacyServerNeverReceivesFramesOrScanCommands() {
        offer = "[1,2]"
        withServer {
            link.command("start")
            until { !link.isActive() }
            assertTrue(link.summary().contains("升级"))
            assertNull(link.ticket())
            assertTrue(successes.isEmpty())
            assertTrue(messages.isEmpty())
            assertTrue(packets.isEmpty())
        }
    }

    @Test fun trackingHoldStillAllowsFramesAndKeepsMap() = withServer {
        link.command("start")
        until { link.ticket() != null && link.viewSupport() != null }
        val generation = link.mapGeneration()
        assertEquals("start",messages.remove())
        val reasons = listOf("dark" to "光线不足","texture" to "纹理不足","lost" to "定位丢失","" to "视觉定位")
        for ((i,pair) in reasons.withIndex()) {
            link.send(link.ticket()!!,sample(i),jpeg())
            val bytes = packets.poll(3,TimeUnit.SECONDS)!!.toByteArray()
            assertEquals("RGS3",String(bytes,0,4,Charsets.US_ASCII))
            val seq = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN).getInt(4)
            upload!!.send(JSONObject().put("type","ack").put("seq",seq).put("mode","vision")
                .put("alignment",if (pair.first.isEmpty()) "vision" else "hold")
                .put("reason",pair.first).toString())
            until { link.alignmentText().contains(pair.second) }
            assertEquals(generation,link.mapGeneration())
            assertTrue(messages.isEmpty())
        }
    }

    @Test fun switchLensOnlyWhenIdleAndDrained() = withServer {
        assertTrue(link.canChangeLens())
        link.command("start")
        assertFalse(link.canChangeLens())
        until { link.ticket() != null }
        val before = link.ticket()!!
        link.send(before,sample(),jpeg())
        assertNotNull(packets.poll(2,TimeUnit.SECONDS))
        link.command("pause")
        assertFalse(link.canChangeLens())
        upload!!.send(JSONObject().put("type","ack").put("seq",1).toString())
        until { link.canChangeLens() }
        link.command("start")
        until { link.ticket() != null }
        link.send(before,sample(1),jpeg())
        val switched=sample(2).copy(lens=Lens(900f,901f,241f,315f))
        link.send(link.ticket()!!,switched,jpeg())
        assertArrayEquals(switched.encode(2,jpeg()),packets.poll(2,TimeUnit.SECONDS)!!.toByteArray())
        assertEquals(listOf("start","pause","start"),messages.toList())
    }

    @Test fun captureBindsBothJpegsAndAcceleration() {
        dualOffer = true
        viewOffer = true
        withServer {
            link.command("start")
            until { link.ticket()!=null && link.wantsPair() && link.wantsImu() }
            val rear = sample()
            val front = rear.copy(time=rear.time+1_000_000L)
            link.send(link.ticket()!!,rear,jpeg(),null,7L,Encoded(front,jpeg()),
                Acceleration(rear.time,Up(0f,-9.8f,0f)))
            val msg = JSONObject(order.poll(2,TimeUnit.SECONDS)!!)
            assertEquals("capture",msg.getString("type"))
            assertEquals(7L,msg.getLong("pair"))
            assertEquals(rear.time,msg.getLong("imu_time_ns"))
            assertEquals(-9.8,msg.getJSONArray("accel").getDouble(1),1e-4)
            assertArrayEquals(front.encode(1,jpeg()),java.util.Base64.getDecoder().decode(msg.getString("front")))
            assertEquals("binary",order.poll(2,TimeUnit.SECONDS))
            assertArrayEquals(rear.encode(1,jpeg()),packets.poll(2,TimeUnit.SECONDS)!!.toByteArray())
        }
    }

    @Test fun waitForBothCameraChannelsBeforeUploading() {
        viewReject = 503
        dualOffer = true
        withServer {
            link.command("start")
            until { link.scanReady() && link.summary().contains("503") }
            assertNull(link.ticket())
            assertFalse(link.wantsPair())
            assertFalse(link.wantsImu())
            assertTrue(packets.isEmpty())
        }
    }

    @Test fun frontPreviewDistinguishesOldServerFromDisconnectedCamera() {
        assertTrue(link.captureText(true).contains("未连接"))
        withServer {
            until { link.scanReady() && link.viewSupport()!=null }
            assertTrue(link.captureText(true).contains("电脑未启用双摄"))
            assertTrue(link.captureText(true).contains("仅本机预览"))
            assertTrue(link.captureText(false).contains("后摄"))
        }
    }

    @Test fun noSecondaryDataOnPartialOffer() {
        dualOffer = true
        withServer {
            link.command("start")
            until { link.ticket()!=null && link.viewSupport()!=null }
            assertFalse(link.wantsPair())
            assertFalse(link.wantsImu())
            val rear = sample()
            link.send(link.ticket()!!,rear,jpeg(),null,7L,Encoded(rear,jpeg()),
                Acceleration(rear.time,Up(0f,-9.8f,0f)))
            assertEquals("binary",order.poll(2,TimeUnit.SECONDS))
        }
    }

    @Test fun gravityNegotiatedOnlyOnScanAndOnlyUntilFirstVision() {
        gravityOffer=1
        withServer {
            link.command("start")
            until { link.ticket() != null && link.wantsGravity() }
            val up=floatArrayOf(0f,-1f,0f)
            fun frame(i:Int,send:Boolean,alignment:String,v:FloatArray?=up) {
                val image=sample(i)
                link.send(link.ticket()!!,image,jpeg(),v)
                if (send) {
                    val g=JSONObject(order.poll(2,TimeUnit.SECONDS)!!)
                    assertEquals(setOf("type","seq","time_ns","up"),g.keySet())
                    assertEquals("gravity",g.getString("type"))
                    assertEquals(i+1,g.getInt("seq"))
                    assertEquals(image.time,g.getLong("time_ns"))
                    assertEquals(-1.0,g.getJSONArray("up").getDouble(1),.00001)
                }
                assertEquals("binary",order.poll(2,TimeUnit.SECONDS))
                assertArrayEquals(image.encode(i+1,jpeg()),packets.poll(2,TimeUnit.SECONDS)!!.toByteArray())
                upload!!.send(JSONObject().put("type","ack").put("seq",i+1)
                    .put("alignment",alignment).put("matches",i+10).toString())
                until { link.alignmentText().contains("匹配 ${i+10}") }
            }
            frame(0,false,"hold",null)
            frame(1,false,"hold",floatArrayOf(Float.NaN,0f,0f))
            frame(2,false,"hold",floatArrayOf(0f,0f,1.1f))
            frame(3,true,"hold")
            frame(4,true,"vision")
            assertFalse(link.wantsGravity())
            frame(5,false,"hold")
            link.command("reset")
            until { link.summary().contains("待机") }
            link.command("start")
            until { link.ticket()!=null && link.wantsGravity() }
            frame(6,true,"vision")
        }
    }

    @Test fun viewCannotEnableGravityOnLegacyScan() = withServer {
        link.command("start")
        until { link.ticket()!=null && link.viewSupport()!=null }
        assertFalse(link.wantsGravity())
        link.send(link.ticket()!!,sample(),jpeg(),floatArrayOf(0f,-1f,0f))
        assertEquals("binary",order.poll(2,TimeUnit.SECONDS))
    }

    @Test fun gravityRefusesStringFlag() {
        gravityOffer="1"
        withServer {
            link.command("start")
            until { link.ticket()!=null }
            assertFalse(link.wantsGravity())
        }
    }

    @Test fun levelLabelComesOnlyFromComputer() = withServer {
        link.command("start")
        until { link.ticket()!=null }
        for ((i,source) in listOf("gravity","camera",null,"unknown").withIndex()) {
            link.send(link.ticket()!!,sample(i),jpeg())
            assertNotNull(packets.poll(2,TimeUnit.SECONDS))
            upload!!.send(JSONObject().put("type","ack").put("seq",i+1)
                .put("alignment","vision").put("matches",21+i).put("level_source",source).toString())
            until { link.alignmentText().contains("匹配 ${21+i}") }
            assertEquals(source=="gravity",link.alignmentText().contains("重力校平"))
            assertEquals(source=="camera",link.alignmentText().contains("首帧方向"))
            assertTrue(link.alignmentText().contains("视觉定位"))
        }
    }
}
