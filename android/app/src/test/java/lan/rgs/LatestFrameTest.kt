package lan.rgs

import org.junit.Assert.*
import org.junit.Test

class LatestFrameTest {
    @Test fun backlogIsOneFrameIncludingWhileUiBusy() {
        var scheduled = 0
        val frames = LatestFrame<Int> { scheduled++ }
        repeat(1000) { frames.offer(it) }
        assertEquals(1,scheduled)
        assertEquals(999,frames.take())
        repeat(3000) { frames.offer(it) }
        assertEquals(1,scheduled)
        frames.complete()
        assertEquals(2,scheduled)
        assertEquals(2999,frames.take())
        frames.complete()
        assertEquals(2,scheduled)
    }

    @Test fun hiddenPreviewRetainsOnlyNewestAndDisconnectClearsIt() {
        var scheduled = 0
        val frames = LatestFrame<Int> { scheduled++ }
        frames.offer(1)
        frames.visible(false)
        assertNull(frames.take())
        frames.complete()
        repeat(100) { frames.offer(it) }
        assertEquals(1,scheduled)
        frames.visible(true)
        assertEquals(2,scheduled)
        assertEquals(99,frames.take())
        frames.offer(42)
        frames.clear()
        frames.complete()
        assertEquals(2,scheduled)
        assertNull(frames.take())
    }
}
