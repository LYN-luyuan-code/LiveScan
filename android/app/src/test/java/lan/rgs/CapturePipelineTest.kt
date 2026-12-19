package lan.rgs

import org.junit.Assert.*
import org.junit.Test
import java.nio.ByteBuffer

class CapturePipelineTest {
    @Test fun rotateBothLumaAndInterleavedChromaWithoutMirroring() {
        val frame = CameraPixels(4,2)
        val y = ByteBuffer.wrap(byteArrayOf(99,1,2,3,4,0,0,5,6,7,8)).apply { position(1) }
        val u = ByteBuffer.wrap(byteArrayOf(11,0,12))
        val v = ByteBuffer.wrap(byteArrayOf(21,0,22))
        frame.copy(0,y,6,1)
        frame.copy(1,u,4,2)
        frame.copy(2,v,4,2)
        assertArrayEquals(byteArrayOf(1,2,3,4,5,6,7,8,21,11,22,12),frame.oriented(0))
        assertArrayEquals(byteArrayOf(5,1,6,2,7,3,8,4,21,11,22,12),frame.oriented(90))
        assertArrayEquals(byteArrayOf(8,7,6,5,4,3,2,1,22,12,21,11),frame.oriented(180))
        assertArrayEquals(byteArrayOf(4,8,3,7,2,6,1,5,22,12,21,11),frame.oriented(270))
        assertEquals(1,y.position())
    }

    @Test fun eachPixelMatchesTheRotatedPrincipalPoint() {
        for (x in 0..5) for (y in 0..3) {
            val data = ByteArray(24)
            data[y*6+x] = 1
            val frame = CameraPixels(6,4)
            frame.copy(0,ByteBuffer.wrap(data),6,1)
            frame.copy(1,ByteBuffer.wrap(ByteArray(6)),3,1)
            frame.copy(2,ByteBuffer.wrap(ByteArray(6)),3,1)
            for (angle in listOf(0,90,180,270)) {
                val lens = Lens(80f,60f,x.toFloat(),y.toFloat()).rotate(6,4,angle)
                val w = if (angle%180==0) 6 else 4
                assertEquals(1,frame.oriented(angle)[lens.cy.toInt()*w+lens.cx.toInt()].toInt())
                assertEquals(if (w==6) 80f else 60f,lens.fx)
            }
        }
    }

    @Test fun cropAndFocalEstimateRespectAspectRatio() {
        val k = Lens(2500f,2600f,2010f,1490f)
        val cropped = k.crop(0,0,4000,3000,640,360)
        assertEquals(400f,cropped.fx,.001f)
        assertEquals(416f,cropped.fy,.001f)
        assertEquals(321.18f,cropped.cx,.002f)
        assertEquals(177.98f,cropped.cy,.002f)
        val zoom = k.crop(1000,750,2000,1500,640,480)
        assertEquals(800f,zoom.fx,.001f)
        assertEquals(832f,zoom.fy,.001f)
        assertEquals(322.86f,zoom.cx,.002f)
        val fallback = estimateLens(4000,3000,8f,6f,5f)
        assertEquals(Lens(2500f,2500f,1999.5f,1499.5f),fallback)
    }

    @Test fun frameTimesAreNeverInvented() {
        val gate = CaptureGate()
        assertFalse(gate.accept(0L))
        assertTrue(gate.accept(1_000_000_000L))
        assertFalse(gate.accept(1_000_000_000L))
        assertFalse(gate.accept(900_000_000L))
        assertTrue(gate.accept(1_066_666_666L))
    }
}
