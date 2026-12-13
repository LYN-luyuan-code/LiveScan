package lan.rgs

import org.junit.Assert.*
import org.junit.Test

class PanelsTest {
    @Test fun portraitFitsCompleteModelBelowCamera() {
        val p = Panels.fit(DisplayMode.BOTH,1140,1850,18)
        assertEquals(760,p.modelHeight)
        assertEquals(1072,p.cameraHeight)
        assertEquals(1090,p.modelTop)
    }

    @Test fun keyboardAndResizingKeepSeparatePanels() {
        for (height in 2..2600) {
            val p = Panels.fit(DisplayMode.BOTH,1140,height,18)
            assertTrue(p.cameraHeight > 0 && p.modelHeight > 0)
            assertTrue(p.cameraHeight <= p.modelTop)
            assertEquals(height,p.modelTop+p.modelHeight)
            assertTrue(p.modelHeight <= 760)
        }
    }

    @Test fun enlargedModesPreserveLiveSurface() {
        assertEquals(Panels(1500,0,1500),Panels.fit(DisplayMode.MODEL,1000,1500,12))
        assertEquals(Panels(1500,1500,0),Panels.fit(DisplayMode.CAMERA,1000,1500,12))
    }
}
