package lan.rgs

import kotlin.math.hypot

// Identical geometry to FIT_CENTER for the protocol's 960 x 640 JPEG.
data class ModelRect(val width: Int, val height: Int) {
    val w = minOf(width.toFloat(),height*1.5f)
    val h = w/1.5f

    fun uv(point: XY): XY? {
        if (w <= 0f || h <= 0f) return null
        val u = (point.x-(width-w)/2)/w
        val v = (point.y-(height-h)/2)/h
        return if (u in 0f..1f && v in 0f..1f) XY(u,v) else null
    }
}

data class Contact(val id: Int, val point: XY)

class ViewMotion(private val slop: Float, private val send: (ViewCommand) -> Unit) {
    var followDragEnabled = true
    private var free = ViewCommand(follow=false)
    private var following = ViewCommand()
    var current = ViewCommand()
        private set
    private var previous = emptyList<Contact>()
    private var rect = ModelRect(0,0)
    private var panning = false
    private var dragging = false

    private fun publish(state: ViewCommand, gesture: ViewCommand = state) {
        current = state
        if (state.follow) following = state else free = state
        send(gesture)
    }

    fun select(follow: Boolean) {
        cancel()
        publish(if (follow) following else free)
    }

    fun reset() {
        cancel()
        val home = ViewCommand(follow=current.follow)
        publish(home,home.copy(fit=!home.follow))
    }

    fun focus(bounds: ModelRect, point: XY) {
        if (current.follow) return
        val uv = bounds.uv(point) ?: return
        send(current.copy(focus=uv))
    }

    fun wheel(bounds: ModelRect, point: XY, factor: Float) {
        val uv = bounds.uv(point) ?: return
        zoomAndPan(factor,uv,null)
    }

    fun cancel() {
        previous = emptyList()
        dragging = false
    }

    // Rebase on every pointer transition and geometry change. Never splice
    // positions from different fingers or different letterbox rectangles.
    fun touch(bounds: ModelRect, contacts: List<Contact>, rebase: Boolean, panButton: Boolean = false) {
        if (contacts.size !in 1..2 || contacts.any { bounds.uv(it.point) == null }) {
            cancel()
            return
        }
        val next = contacts.sortedBy { it.id }
        val old = previous
        if (rebase || bounds != rect || panning != panButton ||
            old.size != next.size || next.indices.any { old[it].id != next[it].id }) {
            previous = next
            rect = bounds
            panning = panButton
            dragging = false
            return
        }
        if (!dragging && next.indices.all { distance(old[it].point,next[it].point) <= slop }) return
        dragging = true
        previous = next
        val before = center(old)
        val after = center(next)
        val dx = after.x-before.x
        val dy = after.y-before.y
        if (next.size == 1 && !panButton) {
            if (current.follow && !followDragEnabled) return
            if (dx != 0f || dy != 0f) {
                val pitch = current.pitch+dy*180f/bounds.w
                val state = current.copy(yaw=(current.yaw-dx*180f/bounds.w)%360f,
                    pitch=if (current.follow) pitch.coerceIn(-14f,60f) else pitch.coerceIn(-89f,89f))
                if (state != current) publish(state)
            }
            return
        }
        val pan = if (dx != 0f || dy != 0f) XY(dx/bounds.w,dy/bounds.h) else null
        val factor = if (next.size == 2) {
            val from = distance(old[0].point,old[1].point)
            val to = distance(next[0].point,next[1].point)
            if (minOf(from,to) <= maxOf(1f,slop)) return
            to/from
        } else 1f
        zoomAndPan(factor,bounds.uv(before) ?: return,pan)
    }

    private fun zoomAndPan(factor: Float, cursor: XY, pan: XY?) {
        if (!factor.isFinite() || factor <= 0f) return
        val zoom = (current.zoom*factor).coerceIn(.2f,6f)
        val scaled = zoom != current.zoom
        if (!scaled && (pan == null || current.follow)) return
        val state = current.copy(zoom=zoom)
        if (state.follow) publish(state)
        else publish(state,state.copy(cursor=if (scaled) cursor else null,pan=pan))
    }

    private fun distance(a: XY,b: XY) = hypot(a.x-b.x,a.y-b.y)
    private fun center(list: List<Contact>): XY {
        val a = list.first().point
        val b = list.last().point
        return XY((a.x+b.x)/2,(a.y+b.y)/2)
    }
}
