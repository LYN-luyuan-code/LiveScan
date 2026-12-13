package lan.rgs

import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder.LITTLE_ENDIAN
import java.nio.FloatBuffer
import java.nio.IntBuffer
import org.junit.Assert.*
import org.junit.Test

fun anchored(): Capture {
    val f = sample(2)
    val raw = f.depth!!
    val smooth = raw.copy(confidence=null)
    val mixed = hybrid(raw.copy(confidence=ByteArray(4800) { if (it%4 == 0) 220.toByte() else 100 }),smooth)
    val points = List(48) {
        Feature(1001+it,(it%8-4)*.12f,(it/8-3)*.1f,-1.2f-it*.003f,.9f)
    }
    return f.copy(depth=mixed, anchor=World(77L,floatArrayOf(.1f,0f,0f),floatArrayOf(0f,0f,0f,1f),
        f.time-5_000_000,points))
}

class Rgs2Test {
    @Test fun goldenV2() {
        val jpg = jpeg()
        val bytes = anchored().encode(4,jpg)
        val b = ByteBuffer.wrap(bytes).order(LITTLE_ENDIAN)
        assertEquals("RGS2",String(bytes,0,4))
        assertEquals(3,b.getInt(120))
        assertEquals(77L,b.getLong(124))
        assertEquals(1_195_000_000L,b.getLong(132))
        assertEquals(.1f,b.getFloat(140))
        assertEquals(1f,b.getFloat(164))
        assertEquals(48,b.getInt(168))
        assertEquals(255,bytes[172].toInt() and 255)
        val start = 172+jpg.size
        assertEquals(1500,b.getShort(start).toInt())
        assertEquals(220,bytes[start+9600].toInt() and 255)
        assertEquals(110,bytes[start+9601].toInt())
        assertEquals(1001,b.getInt(start+14400))
        assertEquals(.9f,b.getFloat(start+14416))
        assertEquals(start+14400+48*20,bytes.size)
        File(System.getProperty("sampleDir")!!,"sample-v2.rgs1").writeBytes(bytes)
    }

    @Test fun strictTimeAndIdentity() {
        val f = anchored()
        val a = f.anchor!!
        val d = f.depth!!
        val jpg = jpeg()
        val empty = a.copy(cloudTime=0,features=emptyList())
        f.copy(rgbTime=f.time+10_000_000,depth=d.copy(time=f.time-12_000_000),anchor=empty).encode(1,jpg)
        for (bad in listOf(f.copy(rgbTime=f.time+10_000_001),f.copy(depth=d.copy(time=f.time-12_000_001)),
                f.copy(anchor=a.copy(id=0)), f.copy(anchor=a.copy(cloudTime=f.time-150_000_001)),
                f.copy(anchor=a.copy(features=a.features+a.features.first())),
                f.copy(anchor=a.copy(features=emptyList())), f.copy(anchor=null)))
            assertThrows(IllegalArgumentException::class.java) { bad.encode(1,jpg) }
    }

    @Test fun mergeOnlySameGridAndTime() {
        val raw = Depth(100,4,1,Lens(4f,4f,2f,0f),byteArrayOf(1,1,2,2,0,0,4,4),
            byteArrayOf(160.toByte(),159.toByte(),-1,0))
        val smooth = raw.copy(mm=byteArrayOf(8,8,7,7,6,6,0,0),confidence=null)
        val d = hybrid(raw,smooth)!!
        assertArrayEquals(byteArrayOf(1,1,7,7,6,6,0,0),d.mm)
        assertArrayEquals(byteArrayOf(160.toByte(),110,110,0),d.confidence)
        assertTrue(d.mixed)
        assertSame(smooth,hybrid(raw.copy(time=99),smooth))
        assertSame(smooth,hybrid(raw.copy(lens=raw.lens.copy(cx=1f)),smooth))
        assertSame(raw,hybrid(raw,null))
    }

    @Test fun featureIdsAndConfidence() {
        val ids = IntBuffer.wrap(intArrayOf(-1,7,7,12,13))
        val input = FloatBuffer.wrap(floatArrayOf(0f,1f,2f,.7f, 3f,4f,5f,.5f, 6f,7f,8f,.95f,
            0f,0f,1f,.49f, Float.NaN,1f,2f,1f))
        val features = selectFeatures(ids,input)
        assertEquals(listOf(7,-1),features.map { it.id })
        assertEquals(6f,features.first().x)
        assertEquals(1024,selectFeatures(IntBuffer.wrap(IntArray(1200){it}),
            FloatBuffer.wrap(FloatArray(4800){.9f})).size)
    }

    @Test fun depthCropAndAxes() {
        val lens = Lens(500f,480f,320f,240f)
        // Depth covers the middle 640 x 360 of 640 x 480.
        val p = floatArrayOf(160f,150f,480f,150f,160f,330f,480f,330f,320f,240f)
        val map = Registration.fromCpu(160,90,lens,p)!!
        assertEquals(Lens(125f,120f,80f,45f),map.lens)
        assertNull(Registration.fromCpu(160,90,lens,p.copyOf().apply { this[6] += 20 }))
        for (swap in listOf(false,true)) for (rx in listOf(false,true)) for (ry in listOf(false,true)) {
            val coords = FloatArray(10)
            for (i in 0..4) {
                val u = Registration.probes[i*2]
                val v = Registration.probes[i*2+1]
                val x = if (swap) v else u
                val y = if (swap) u else v
                coords[2*i] = if (rx) 640f*(1-x) else 640f*x
                coords[2*i+1] = if (ry) 480f*(1-y) else 480f*y
            }
            val reg = Registration.fromCpu(if (swap) 3 else 4,if (swap) 4 else 3,lens,coords)!!
            val src = ByteArray(12)
            for (y in 0..2) for (x in 0..3) {
                val a = if (rx) 3-x else x
                val b = if (ry) 2-y else y
                src[if (swap) a*3+b else b*4+a] = (y*4+x).toByte()
            }
            assertArrayEquals(ByteArray(12){it.toByte()},reg.pack(ByteBuffer.wrap(src),if (swap) 3 else 4,1,1))
            assertEquals(3.125f,reg.lens.fx,.0001f)
            assertEquals(3f,reg.lens.fy,.0001f)
        }
    }
}
