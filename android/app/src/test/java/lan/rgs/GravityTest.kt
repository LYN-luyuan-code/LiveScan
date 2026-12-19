package lan.rgs

import org.junit.Assert.*
import org.junit.Test
import kotlin.math.sqrt

class GravityTest {
    @Test fun rearSensorAxesAgreeWithRotatedJpeg() {
        val g=Up(0f,1f,0f)
        for (sensor in listOf(0,90,180,270)) {
            assertEquals(Up(0f,-1f,0f),g.forJpeg(sensor,0,null).clean())
            assertEquals(Up(0f,-1f,0f),Up(1f,0f,0f).forJpeg(sensor,90,null).clean())
            assertEquals(Up(0f,-1f,0f),Up(0f,-1f,0f).forJpeg(sensor,180,null).clean())
            assertEquals(Up(0f,-1f,0f),Up(-1f,0f,0f).forJpeg(sensor,270,null).clean())
            assertEquals(Up(0f,0f,-1f),Up(0f,0f,1f).forJpeg(sensor,0,null).clean())
        }
    }

    @Test fun validatePhysicalAxisBeforeApplyingCalibration() {
        val up=Up(0f,1f,0f)
        val f=sqrt(.5f)
        val physical=up.forJpeg(90,0,floatArrayOf(f,-f,0f,0f))
        assertEquals(-1f,physical.y,.00001f)
        val corrected=up.forJpeg(0,0,floatArrayOf(.999848f,0f,0f,.0174524f))
        assertEquals(.0349f,corrected.z,.001f)
        assertEquals(Up(0f,-1f,0f),up.forJpeg(0,0,floatArrayOf(0f,0f,0f,1f)).clean())
        assertEquals(Up(0f,-1f,0f),up.forJpeg(0,0,floatArrayOf(Float.NaN)).clean())
    }

    private fun Up.clean()=Up(x+0f,y+0f,z+0f)
    @Test fun timeNormQualityAndMotionGate() {
        val q=GravityWindow()
        val start=900_000_000L
        q.add(start,0f,9.8f,0f,3)
        assertNull(q.closest(start))
        q.add(start+20_000_000,0f,9.8f,0f,2)
        assertEquals(1f,q.closest(start+100_000_000)!!.y,.00001f)
        assertNull(q.closest(start+100_000_001))
        q.add(start+40_000_000,9.8f,0f,0f,3)
        assertNull(q.closest(start+40_000_000))
        for (v in listOf(Float.NaN,0f,7f,11.1f)) {
            q.add(start+60_000_000,0f,v,0f,3)
            assertNull(q.closest(start+60_000_000))
        }
        q.add(start+80_000_000,0f,9.8f,0f,1)
        assertNull(q.closest(start+80_000_000))
    }
}
