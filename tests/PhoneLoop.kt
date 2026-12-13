package lan.rgs

import java.io.ByteArrayInputStream
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.file.Files
import java.nio.file.Path
import java.util.concurrent.ConcurrentLinkedQueue
import java.util.concurrent.atomic.AtomicInteger
import javax.imageio.ImageIO
import javax.crypto.KeyGenerator

// Temporary storage and a JVM key stand in for the Android sandbox and
// hardware keystore. Only synthetic scanner endpoints are used here.
private class HistoryFixture(private val path: Path) : HistoryFile {
    private val secret = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()
    override fun read() = if (Files.exists(path)) Files.readAllBytes(path) else null
    override fun replace(bytes: ByteArray) { Files.write(path, bytes) }
    override fun clear() { Files.deleteIfExists(path) }
    fun reopen() = DeviceHistory(this) { secret }
}

// Exercise the production Kotlin Link + Packet classes without pretending to run ARCore.
fun main(args: Array<String>) {
    val callback = AtomicInteger()
    val dir = Files.createTempDirectory("rgs-jvm-")
    val storage = HistoryFixture(dir.resolve("history"))
    val link = Link { bytes ->
        val image = ImageIO.read(ByteArrayInputStream(bytes.toByteArray()))
        check(image.width == 960 && image.height == 640)
        callback.incrementAndGet()
    }
    fun until(client: Link = link, test: () -> Boolean) {
        val stop = System.nanoTime()+8_000_000_000L
        while (!test()) {
            check(System.nanoTime()<stop) { "timeout: "+client.summary() }
            client.tick()
            Thread.sleep(10)
        }
    }
    try {
        val jpg = File("builds/jvm/fixture.jpg").readBytes()
        val k = Lens(215f,215f,128f,96f)
        val n = 256*192
        val mm = ByteBuffer.allocate(2*n).order(ByteOrder.LITTLE_ENDIAN).apply {
            repeat(n) { putShort((1400 + (it%256)*2).toShort()) }
        }.array()
        val first = args[0].toInt()
        val second = args[1].toInt()
        check(first != second)
        val paired = ConcurrentLinkedQueue<String>()
        fun attempt(client: Link, port: Int, code: String) {
            client.connect("127.0.0.1", port, code) { target ->
                storage.reopen().remember(target, code)
                paired.add(target)
            }
        }
        val a = "127.0.0.1:$first"
        val b = "127.0.0.1:$second"
        attempt(link, first, "testing123")
        link.command("start")
        until { link.ticket()!=null && callback.get()>0 }
        check(paired.toList() == listOf(a))
        storage.reopen().rename(a, "书房电脑")
        check(storage.reopen().list().single().title == "书房电脑")
        check(link.frameVersion()==2)
        until { link.quality() == "balanced" && link.nextQuality() == "balanced" }
        check(!link.setQuality("test"))
        check(link.setQuality("high"))
        until { link.quality() == "high" && link.nextQuality() == "high" &&
            link.voxelMm() == 5.0 && !link.qualityBusy() }
        until { link.liveMode() == false }
        until { link.liveRadius() == 5.0 }
        check(link.liveRadiusOptions() == listOf(1.0,1.5,2.0,3.0,5.0,8.0,12.0,16.0))
        check(link.liveReach() == null)
        check(!link.setLiveRadius(2.75))
        check(link.setLiveRadius(16.0))
        until { link.liveRadius() == 16.0 && !link.liveRadiusBusy() }
        check(link.setLive(true))
        until { link.liveMode() == true && !link.liveBusy() }
        check(link.setLiveRadius(3.0))
        until { link.liveRadius() == 3.0 && !link.liveRadiusBusy() }
        val q = floatArrayOf(0f,0f,0f,1f)
        val points = List(48) { i -> Feature(i, (i%8-4)*.12f, (i/8-3)*.15f, -1.66f, .92f) }
        val motion = ViewMotion(1f) { link.changeView(it) }
        val rect = ModelRect(960,640)
        motion.touch(rect,listOf(Contact(0,XY(380f,280f))),true)
        motion.touch(rect,listOf(Contact(0,XY(540f,360f))),false)
        check(motion.current == ViewCommand(yaw=-30f,pitch=15f))
        for (i in 1..9) {
            val t = System.nanoTime()
            val d = when(i) {
                1 -> null
                2 -> Depth(t,256,192,k,mm)
                else -> Depth(t,256,192,k,mm,ByteArray(n) { 220.toByte() })
            }
            val anchor = World(55L, FloatArray(3), q, t, points)
            val frame = Capture(t,t,256,192,k,floatArrayOf(.01f*i,0f,0f),q,d,anchor)
            link.send(link.ticket()!!,frame,jpg)
            until { link.ticket()!=null }
        }
        link.command("pause")
        until { (link.liveReach() ?: 0.0) in 1.75..3.0 }
        check(link.setQuality("ultra"))
        until { link.nextQuality() == "ultra" && !link.qualityBusy() }
        check(link.quality() == "high" && link.voxelMm() == 5.0)
        motion.select(false)
        motion.select(true)
        check(motion.current == ViewCommand(yaw=-30f,pitch=15f))
        check(link.setLive(false))
        until { link.liveMode() == false && !link.liveBusy() }
        check(link.liveRadius() == 3.0 && link.liveReach() == null)
        check(link.quality() == "high" && link.nextQuality() == "ultra")
        Thread.sleep(150)
        val before = callback.get()
        link.setView(31f,10f,1.35f,false)
        until { callback.get()>before }
        check(link.viewControls())
        val free = ViewCommand(follow=false)
        fun change(command: ViewCommand) {
            val previous = callback.get()
            link.changeView(command)
            until { callback.get()>previous }
        }
        change(free.copy(fit=true))
        // Scan acknowledgements can precede the half-second viewer status.
        until { (link.scanRange()?.visible ?: 0) > 0 }
        change(free.copy(focus=XY(.53f,.51f)))
        until { link.canLock() }
        check(link.filter("radius_m", .50))
        until { !link.filterBusy() && link.scanRange()?.radius == .5 }
        // Use the post-pause filter response. A queued viewer status can still
        // describe an earlier, smaller map while the last uploads finish.
        val total = link.scanRange()!!.total
        check(link.scanRange()!!.visible in 1 until total)
        check(link.filter("far_m", 3.0))
        until { !link.filterBusy() && link.scanRange()?.far == 3.0 }
        check(link.filter("radius_m", 0.0))
        until { !link.filterBusy() && link.scanRange()?.radius == 0.0 && link.scanRange()?.visible == total }
        change(free.copy(zoom=1.65f,pan=XY(.08f,-.03f),cursor=XY(.4f,.35f)))
        change(free.copy(fit=true))
        val finalFree=callback.get()
        link.setView(0f,0f,1.4f,true)
        until { callback.get()>finalFree }
        link.command("start")
        until { link.ticket()!=null }
        link.command("stop")
        Thread.sleep(200)
        println("Kotlin callback count="+callback.get())
        check(callback.get()>3)
        // First computer still has an active scanner. The second client
        // sees JPEG/status traffic but cannot claim a successful pairing.
        val other = Link { }
        val beforeFailure = storage.read()!!
        try {
            attempt(other, first, "testing123")
            until(other) { other.viewSupport()!=null && other.summary().contains("409") }
            check(!other.scanReady())
            check(paired.toList() == listOf(a))
        } finally {
            other.close()
        }
        attempt(link, second, "invalid1234")
        until { link.failure()!=null }
        check(!link.scanReady() && link.viewSupport()==null)
        check(paired.toList() == listOf(a))
        check(beforeFailure.contentEquals(storage.read()))
        attempt(link, second, "second1234")
        until { link.scanReady() && link.viewSupport()!=null }
        check(link.target()==b && link.ticket()==null)
        check(paired.toList() == listOf(a,b))
        check(storage.reopen().list().map { it.target } == listOf(b, a))
        val sealed = storage.read()!!
        for (value in listOf("testing123", "second1234", "invalid1234")) {
            check(!sealed.toString(Charsets.ISO_8859_1).contains(value))
        }
        check(link.scanRange()?.far == 5.0)
        check(link.quality() == "balanced" && link.nextQuality() == "balanced")
        // Automatic foreground recovery must not create a new history event.
        link.suspendForBackground()
        link.resumeForeground(false)
        until { link.scanReady() && link.viewSupport()!=null }
        check(paired.toList() == listOf(a,b))
        check(sealed.contentEquals(storage.read()))
        // Reopen from disk and connect with the credential of the older entry.
        val restored = storage.reopen()
        val selected = restored.list().last()
        attempt(link, selected.port.toInt(), restored.code(selected.target))
        until { link.scanReady() && link.viewSupport()!=null }
        check(link.target()==a && link.ticket()==null)
        check(link.scanRange()?.far == 3.0)
        check(paired.toList() == listOf(a,b,a))
        check(storage.reopen().list().map { it.title } == listOf("书房电脑", b))
        storage.reopen().remove(a)
        check(storage.reopen().list().single().target == b)
        check(runCatching { storage.reopen().code(a) }.isFailure)
        storage.reopen().clear()
        check(storage.reopen().list().isEmpty())
        println("Two studios: save, restore, switch, rename, failures and deletion OK")
    } finally {
        link.close()
        storage.clear()
        Files.deleteIfExists(dir)
    }
}
