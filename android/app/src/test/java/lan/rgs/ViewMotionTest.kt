package lan.rgs

import org.junit.Assert.*
import org.junit.Test

class ViewMotionTest {
    private val sent = mutableListOf<ViewCommand>()
    private val control = ViewMotion(2f) { sent.add(it) }
    private val box = ModelRect(900,1200) // 900 x 600, y=300..900
    private fun finger(id: Int,x: Int,y: Int) = Contact(id,XY(x.toFloat(),y.toFloat()))

    @Test fun fitCenterAndBlackBars() {
        assertNull(box.uv(XY(100f,299f)))
        assertNull(box.uv(XY(100f,901f)))
        assertNull(ModelRect(0,0).uv(XY(0f,0f)))
        assertEquals(XY(0f,0f),box.uv(XY(0f,300f)))
        assertEquals(XY(1f,1f),box.uv(XY(900f,900f)))
        val wide = ModelRect(1200,600)
        assertNull(wide.uv(XY(149f,300f)))
        assertEquals(XY(.25f,.5f),wide.uv(XY(375f,300f)))
        control.select(false)
        control.focus(box,XY(450f,20f))
        assertEquals(1,sent.size)
        control.focus(box,XY(225f,750f))
        assertEquals(XY(.25f,.75f),sent.last().focus)
        assertNull(control.current.focus)
    }

    @Test fun rotationDirectionsAndModeMemory() {
        control.select(false)
        control.touch(box,listOf(finger(4,200,400)),true)
        control.touch(box,listOf(finger(4,290,445)),false)
        assertEquals(-18f,control.current.yaw)
        assertEquals(9f,control.current.pitch)
        control.touch(box,listOf(finger(4,290,900)),false)
        assertEquals(89f,control.current.pitch)
        control.wheel(box,XY(450f,600f),2f)
        val saved = control.current
        assertEquals(2.8f,saved.zoom)
        assertEquals(XY(.5f,.5f),sent.last().cursor)
        control.select(true)
        assertEquals(ViewCommand(),sent.last())
        control.select(false)
        assertEquals(saved,sent.last())
        control.reset()
        assertEquals(ViewCommand(follow=false,fit=true),sent.last())
        control.select(true)
        control.select(false)
        assertEquals(ViewCommand(follow=false),sent.last())
    }

    @Test fun pinchAndPanUsePreviousCentroid() {
        control.select(false)
        control.touch(box,listOf(finger(1,225,450),finger(2,675,450)),true)
        control.touch(box,listOf(finger(2,810,510),finger(1,270,510)),false)
        val move = sent.last()
        assertEquals(XY(.5f,.25f),move.cursor)
        assertEquals(XY(.1f,.1f),move.pan)
        assertEquals(1.68f,move.zoom,.0001f)
        assertNull(control.current.pan)
        assertNull(control.current.cursor)
        control.touch(box,listOf(finger(1,180,510),finger(2,720,510)),false)
        assertEquals(XY(-.1f,0f),sent.last().pan)
        assertNull(sent.last().cursor)
    }

    @Test fun noJumpWhenPointerChangesOrLeavesImage() {
        control.select(false)
        control.touch(box,listOf(finger(1,100,500)),true)
        control.touch(box,listOf(finger(1,100,500),finger(2,800,800)),true)
        control.touch(box,listOf(finger(2,800,800)),true)
        control.touch(box,listOf(finger(2,801,801)),false)
        control.touch(box,listOf(finger(7,200,500)),false)
        control.touch(box,listOf(finger(7,200,250)),false)
        control.touch(box,listOf(finger(7,600,400)),false)
        assertEquals(1,sent.size)
        control.touch(box,listOf(finger(7,610,400)),false)
        assertEquals(-2f,sent.last().yaw)
        control.touch(ModelRect(600,900),listOf(finger(7,100,400)),false)
        assertEquals(2,sent.size)
    }

    @Test fun followOffsetsSurvivePinchAndNeverMoveCenter() {
        control.select(true)
        control.focus(box,XY(300f,500f))
        control.touch(box,listOf(finger(1,100,500)),true)
        control.touch(box,listOf(finger(1,400,600)),false)
        control.touch(box,listOf(finger(1,200,500),finger(2,400,500)),true)
        control.touch(box,listOf(finger(1,100,600),finger(2,500,600)),false)
        assertEquals(3,sent.size)
        assertEquals(ViewCommand(-60f,20f,2.8f),sent.last())
        val before = sent.size
        control.touch(box,listOf(finger(1,150,650),finger(2,550,650)),false)
        control.touch(box,listOf(finger(1,230,450)),true,true)
        control.touch(box,listOf(finger(1,480,550)),false,true)
        control.focus(box,XY(450f,600f))
        assertEquals(before,sent.size)
        assertTrue(sent.all { it.follow && it.pan == null && it.cursor == null && it.focus == null && !it.fit })
        control.reset()
        assertEquals(ViewCommand(),sent.last())
    }

    @Test fun followUsesImageWidthAndClampsPitchWhileMoving() {
        val wide = ModelRect(1200,600)
        control.touch(wide,listOf(finger(1,500,200)),true)
        control.touch(wide,listOf(finger(1,410,100)),false)
        assertEquals(ViewCommand(18f,-14f),control.current)
        control.touch(wide,listOf(finger(1,500,590)),false)
        assertEquals(ViewCommand(0f,60f),control.current)
        control.touch(wide,listOf(finger(1,500,540)),false)
        assertEquals(50f,control.current.pitch)
        control.touch(wide,listOf(finger(1,30,250)),false)
        control.touch(wide,listOf(finger(1,420,120)),false)
        assertEquals(3,sent.size)
    }

    @Test fun followAndOrbitRememberTheirOwnAnglesZoomAndReset() {
        control.touch(box,listOf(finger(1,200,400)),true)
        control.touch(box,listOf(finger(1,300,440)),false)
        control.wheel(box,XY(450f,600f),2f)
        val follow = control.current
        control.select(false)
        control.touch(box,listOf(finger(1,600,600)),true)
        control.touch(box,listOf(finger(1,500,500)),false)
        control.wheel(box,XY(450f,600f),.5f)
        val free = control.current
        assertEquals(ViewCommand(20f,-20f,.7f,false),free)
        control.select(true)
        assertEquals(follow,control.current)
        control.reset()
        assertEquals(ViewCommand(),sent.last())
        control.select(false)
        assertEquals(free,control.current)
        control.reset()
        assertTrue(sent.last().fit)
        control.select(true)
        assertEquals(ViewCommand(),control.current)
    }

    @Test fun legacyFollowOnlyZoomsWhileFreeStillRotates() {
        control.followDragEnabled = false
        control.touch(box,listOf(finger(1,200,400)),true)
        control.touch(box,listOf(finger(1,300,440)),false)
        assertTrue(sent.isEmpty())
        control.wheel(box,XY(450f,600f),2f)
        assertEquals(ViewCommand(zoom=2.8f),sent.last())
        control.select(false)
        control.touch(box,listOf(finger(1,200,400)),true)
        control.touch(box,listOf(finger(1,300,440)),false)
        assertEquals(ViewCommand(-20f,8f,1.4f,false),control.current)
    }
}
