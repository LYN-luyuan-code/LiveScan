package lan.rgs

import org.junit.Assert.*
import org.junit.Test

class InertialTest {
    @Test fun stableWindowAndAxes() {
        val window = AccelerationWindow()
        val start = 1_000_000_000L
        repeat(5) { window.add(start + it*10_000_000L,0f,9.81f,0f,3) }
        val sample = window.closest(start+45_000_000L,90,0,null,null)!!
        assertEquals(start+20_000_000L,sample.time)
        assertEquals(-9.81f,sample.vector.y,.001f)
        assertEquals(-9.81f,window.closest(start+45_000_000L,90,90,null,null)!!.vector.x,.001f)
        assertNull(window.closest(start+45_000_000L,90,0,null,Up(1f,0f,0f)))
        assertNull(window.closest(start+85_000_000L,90,0,null,null))
        window.add(start+50_000_000L,1.8f,9.65f,0f,3)
        assertNull(window.closest(start+50_000_000L,90,0,null,null))
        window.add(start+60_000_000L,0f,16f,0f,3)
        window.add(start+70_000_000L,0f,9.81f,0f,0)
        assertNull(window.closest(start+70_000_000L,90,0,null,null))
    }

    @Test fun frontRotationAndPairTime() {
        assertEquals(listOf(270,0,90,180),listOf(0,90,180,270).map { frontAngle(270,it) })
        assertTrue(synchronizedPair(100_000_000L,80_000_000L))
        assertFalse(synchronizedPair(100_000_000L,120_000_001L))
        assertFalse(synchronizedPair(10L,0L))
    }
}
