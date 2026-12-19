package lan.rgs

import org.junit.Assert.*
import org.junit.Test
import java.nio.ByteBuffer

class LocalPreviewTest {
    private fun plane(data: ByteArray, row: Int, step: Int, start: Int=0) =
        PreviewPlane(ByteBuffer.wrap(data).apply { position(start) },row,step)

    @Test fun independentPreviewReadsStridedUnmirroredYuv() {
        val y = plane(byteArrayOf(0,16,48,80,112,0,0,144.toByte(),176.toByte(),208.toByte(),235.toByte()),6,1,1)
        val chroma = plane(byteArrayOf(-128,0,-128),4,2)
        val normal = localRgb(4,2,0,160,y,chroma,chroma)
        assertEquals(4,normal.width)
        assertEquals(2,normal.height)
        assertEquals(0xff000000.toInt(),normal.colors[0])
        assertEquals(0xffffffff.toInt(),normal.colors[7])
        for (angle in listOf(0,90,180,270)) {
            val image = localRgb(4,2,angle,160,y,chroma,chroma)
            for (i in 0..7) {
                val p = Lens(1f,1f,(i%4).toFloat(),(i/4).toFloat()).rotate(4,2,angle)
                assertEquals(normal.colors[i],image.colors[p.cy.toInt()*image.width+p.cx.toInt()])
            }
        }
        assertEquals(1,y.data.position())
        val b = localRgb(4,2,90,2,y,chroma,chroma)
        assertEquals(1,b.width)
        assertEquals(2,b.height)
    }

    @Test fun rgbAndPreviewThrottleDoNotDependOnServerOrJpegQueue() {
        val y = plane(ByteArray(4){82},2,1)
        val u = plane(byteArrayOf(90),1,1)
        val v = plane(byteArrayOf(240.toByte()),1,1)
        val red = localRgb(2,2,0,160,y,u,v).colors.first()
        assertTrue((red shr 16 and 255) > 240)
        assertTrue((red and 255) < 10)
        val gate = LocalPreviewGate(125)
        assertTrue(gate.accept(0))
        assertFalse(gate.accept(60))
        assertTrue(gate.accept(125))
        assertTrue(gate.accept(1000))
    }

    @Test fun closedDevicesGateReopenAndStaleCallbacksCannotRestartCamera() {
        val gate = CameraCloseGate<String>()
        val calls = mutableListOf<Int>()
        gate.closing("rear")
        gate.closing("front")
        gate.afterClose { calls.add(1) }
        gate.closed("rear")
        assertTrue(calls.isEmpty())
        gate.closed("front")
        gate.closed("front")
        assertEquals(listOf(1),calls)
        gate.closing("old")
        gate.afterClose { calls.add(2) }
        gate.cancel()
        gate.closed("old")
        gate.afterClose { calls.add(3) }
        assertEquals(listOf(1,3),calls)
    }
}
