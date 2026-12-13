package lan.rgs

import org.junit.Assert.*
import org.junit.Test
import java.nio.ByteBuffer
import java.nio.FloatBuffer
import java.nio.IntBuffer

class CapturePipelineTest {
    @Test fun probeEveryFrameButThrottleOnlyRgbFallback() {
        val gate = CaptureGate()
        var sent = 0
        val start = 5_000_000_000L
        for (i in 0 until 60) {
            val t = start+i*1_000_000_000L/60
            assertTrue(gate.probe(t))
            assertFalse(gate.probe(t))
            if (gate.allow(t,false)) {
                gate.accepted(t,null)
                sent++
            }
            assertTrue(gate.allow(t,true))
        }
        assertEquals(4,sent)
        gate.accepted(start,start)
        assertNotNull(gate.issue(start+1,start))
        assertNotNull(gate.issue(start,0))
        assertNull(gate.issue(start+12_000_001,start+1))
        assertNotNull(gate.issue(start+12_000_002,start+1))
        assertNotNull(gate.issue(start,start+12_000_001))
        gate.reset()
        assertNull(gate.issue(start,start))
        assertTrue(gate.allow(start,false))
    }

    @Test fun chromaInterleaveMatchesOriginalWithPaddingAndOffset() {
        val u = ChromaPlane()
        val v = ChromaPlane()
        for (step in listOf(2,1,3)) for (padding in listOf(0,13)) {
            val w = 96
            val h = 72
            val span = (w-1)*step+1
            val row = span+padding
            fun plane(offset: Int) = ByteBuffer.allocateDirect((h-1)*row+span+7).apply {
                for (i in 7 until capacity()) put(i,(i+offset).toByte())
                position(7)
            }
            val a = plane(61)
            val b = plane(3)
            val out = ByteArray(w*h*2)
            val expected = ByteArray(out.size)
            copyPlane(a,row,step,w,h,expected,1,2)
            copyPlane(b,row,step,w,h,expected,0,2)
            u.snapshot(a,row,step,w,h)
            v.snapshot(b,row,step,w,h)
            assertEquals(7,a.position())
            a.put(7,0)
            b.put(7,0)
            u.interleave(out,1)
            v.interleave(out,0)
            assertArrayEquals(expected,out)
        }
    }

    @Test fun pointCloudSnapshotIsIndependentAndNoStaleFeatures() {
        val cloud = CloudSnapshot()
        val world = World(9L,FloatArray(3),floatArrayOf(0f,0f,0f,1f))
        val ids = intArrayOf(4,7,4)
        val xyz = floatArrayOf(1f,2f,3f,.7f,0f,1f,2f,.8f,2f,3f,4f,.9f)
        val expected = selectFeatures(IntBuffer.wrap(ids),FloatBuffer.wrap(xyz))
        cloud.snapshot(1_000_000_000L,850_000_000L,IntBuffer.wrap(ids),FloatBuffer.wrap(xyz))
        ids.fill(0)
        xyz.fill(0f)
        assertEquals(expected,cloud.attach(world).features)
        cloud.snapshot(1_000_000_000L,849_999_999L,IntBuffer.wrap(ids),FloatBuffer.wrap(xyz))
        assertSame(world,cloud.attach(world))
    }

    @Test fun inverseMappingRequiresMeasuredCropAndValidAxes() {
        val k = Lens(500f,480f,320f,240f)
        val t = floatArrayOf(.25f,1f/6,.75f,1f/6,.25f,5f/6,.75f,5f/6,.5f,.5f)
        val reg = Registration.fromImage(160,90,k,640,480,t)!!
        assertEquals(125f,reg.lens.fx,.001f)
        assertEquals(120f,reg.lens.fy,.001f)
        assertEquals(45f,reg.lens.cy,.001f)
        for (bad in listOf(Float.NaN,-.1f,.4f))
            assertNull(Registration.fromImage(160,90,k,640,480,t.copyOf().apply { this[1] = bad }))
        val flipped = Registration.fromImage(4,3,k,640,480,
            floatArrayOf(.25f,.75f,.75f,.75f,.25f,.25f,.75f,.25f,.5f,.5f))!!
        val buf = ByteBuffer.allocateDirect(28)
        for (i in 0 until 24) buf.put((2-i/8)*10+i%8,i.toByte())
        assertArrayEquals(ByteArray(24) { it.toByte() },flipped.pack(buf,10,2,2))
    }
}
