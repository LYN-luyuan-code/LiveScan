package lan.rgs

import org.junit.Assert.*
import org.junit.Test
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder.LITTLE_ENDIAN

fun jpeg() = File(System.getProperty("fixture")!!).readBytes()

fun sample(mode: Int): Capture {
    val time = 1_000_000_000L+mode*100_000_000L
    val mm = ByteBuffer.allocate(80*60*2).order(LITTLE_ENDIAN)
    repeat(4800) { mm.putShort((1500+it%80).toShort()) }
    val d = if (mode == 0) null else Depth(time-2_000_000,80,60,Lens(75f,75f,40f,30f),
        mm.array(),if (mode == 2) ByteArray(4800) { 220.toByte() } else null)
    return Capture(time,time-1_000_000,320,240,Lens(300f,300f,160f,120f),
        floatArrayOf(.1f,.2f,.3f),floatArrayOf(0f,0f,0f,1f),d)
}

class PacketTest {
    @Test fun goldenPackets() {
        val dir = File(System.getProperty("sampleDir")!!).apply { mkdirs() }
        val jpg = jpeg()
        listOf("rgb","depth","raw").forEachIndexed { mode, name ->
            val packet = sample(mode).encode(mode+1,jpg)
            val b = ByteBuffer.wrap(packet).order(LITTLE_ENDIAN)
            assertEquals("RGS1",String(packet,0,4))
            assertEquals(mode+1,b.getInt(4))
            assertEquals(1_000_000_000L+mode*100_000_000L,b.getLong(8))
            assertEquals(320,b.getInt(32))
            assertEquals(300f,b.getFloat(48))
            assertEquals(.1f,b.getFloat(80))
            assertEquals(1f,b.getFloat(104))
            assertEquals(jpg.size,b.getInt(108))
            assertEquals(if (mode == 0) 0 else 9600,b.getInt(112))
            assertEquals(if (mode == 2) 4800 else 0,b.getInt(116))
            assertEquals(mode,b.getInt(120))
            assertEquals(124+jpg.size+b.getInt(112)+b.getInt(116),packet.size)
            assertEquals(0xff,packet[124].toInt() and 255)
            if (mode == 0) {
                assertEquals(0L,b.getLong(24))
                assertEquals(0L,b.getLong(40))
                assertEquals(0L,b.getLong(64))
                assertEquals(0L,b.getLong(72))
            } else assertEquals(1500,b.getShort(124+jpg.size).toInt())
            File(dir,"sample-$name.rgs1").writeBytes(packet)
        }
    }

    @Test fun rejectStaleOrInvalid() {
        val f = sample(2)
        val d = f.depth!!
        val jpg = jpeg()
        for (bad in listOf(f.copy(rgbTime=f.time+33_000_001),f.copy(depth=d.copy(time=f.time-50_000_001)),
            f.copy(depth=d.copy(confidence=ByteArray(9))), f.copy(width=4097)))
            assertThrows(IllegalArgumentException::class.java) { bad.encode(1,jpg) }
        assertThrows(IllegalArgumentException::class.java) { f.encode(1,ByteArray(12*1024*1024)) }
    }

    @Test fun croppedAndRotated() {
        val crop = Registration.fromUv(160,90,floatArrayOf(.5f,.5f,1.25f,.5f,.5f,1.8333334f))!!
        assertEquals(120f,crop.lens.fx,.001f)
        assertEquals(120f,crop.lens.fy,.001f)
        assertEquals(45f,crop.lens.cy,.001f)
        val rotated = Registration.fromUv(2,3,floatArrayOf(.5f,.5f,.5f,1.5f,-.5f,.5f))!!
        assertEquals(3,rotated.width)
        assertEquals(2,rotated.height)
        val padded = ByteBuffer.wrap(byteArrayOf(9,1,9,2,9,9,3,9,4,9,9,5,9,6))
        padded.position(1)
        assertArrayEquals(byteArrayOf(2,4,6,1,3,5),rotated.pack(padded,5,2,1))
        assertNull(Registration.fromUv(2,3,floatArrayOf(0f,0f,1f,1f,0f,1f)))
    }

    @Test fun interleavedPlanes() {
        val out = ByteArray(8)
        copyPlane(ByteBuffer.wrap(byteArrayOf(1,2,0,3,4)),3,1,2,2,out,0,1)
        copyPlane(ByteBuffer.wrap(byteArrayOf(6,0,8)),4,2,2,1,out,5,2)
        copyPlane(ByteBuffer.wrap(byteArrayOf(5,0,7)),4,2,2,1,out,4,2)
        assertArrayEquals(byteArrayOf(1,2,3,4,5,6,7,8),out)
    }
}

