package lan.rgs

import org.junit.Assert.*
import org.junit.Test
import kotlin.math.abs

class CameraGeometryTest {
    @Test fun textureUsesTheSensorTransformOnlyOnce() {
        for (sensor in listOf(0,90,180,270)) for (display in listOf(0,90,180,270)) {
            val t = RearGeometry(sensor,display)
            assertEquals((sensor-display+360)%360,t.jpeg)
            assertEquals(t.jpeg,(sensor+t.texture+360)%360)
            val (sx,sy) = t.previewScale(640,480,900,540)
            val a = if(sensor%180 == 0) 640 else 480
            val b = if(sensor%180 == 0) 480 else 640
            assertEquals(900*sx/a,540*sy/b,.00001f)
            assertTrue(sx>0 && sy>0)
            val width = if (display%180 == 0) 900*sx else 540*sy
            val height = if (display%180 == 0) 540*sy else 900*sx
            assertTrue(width <= 900.01 && height <= 540.01)
            assertTrue(abs(width-900)<.01 || abs(height-540)<.01)
        }
        assertEquals(0,RearGeometry(90,0).texture)
        assertEquals(0,RearGeometry(270,0).texture)
    }

    @Test fun zoomAndScalerCropAgreeOnOpticalCenter() {
        val k=Lens(2400f,2440f,2012f,1500f)
        val ratio=k.zoom(4000,3000,2f).crop(0,0,4000,3000,640,480)
        val crop=k.crop(1000,750,2000,1500,640,480)
        assertEquals(crop,ratio)
        assertEquals(768f,ratio.fx,.001f)
        assertEquals(323.5f,ratio.cx,.001f)
        val wide=k.zoom(4000,3000,.5f).crop(0,0,4000,3000,640,480)
        assertEquals(192f,wide.fx,.001f)
        assertEquals(320.5f,wide.cx,.001f)
        val portrait=ratio.rotate(640,480,270)
        assertEquals(639-ratio.cx,portrait.cy)
        assertEquals(ratio.fy,portrait.fx)
    }

    @Test fun neverInventUnsupportedZoomStops() {
        assertEquals(emptyList<Float>(),zoomStops(1f,1f))
        assertEquals(listOf(.6f,2f,3f),zoomStops(.6f,3f))
        assertEquals(listOf(1.7f),zoomStops(1f,1.7f))
        assertEquals(listOf(.55f,2f,3f,5f),zoomStops(.55f,30f))
        assertTrue(zoomStops(Float.NaN,5f).isEmpty())
    }
}
