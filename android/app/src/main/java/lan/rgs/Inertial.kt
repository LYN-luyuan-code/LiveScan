package lan.rgs

import kotlin.math.abs
import kotlin.math.sqrt

internal data class Encoded(val frame: Capture, val jpeg: ByteArray)
internal data class Acceleration(val time: Long, val vector: Up)

internal fun frontAngle(sensor: Int,display: Int) = (sensor+display)%360

internal fun synchronizedPair(rear: Long,front: Long) =
    rear>0L && front>0L && abs(rear-front)<=20_000_000L

/** Specific force including gravity, in m/s². Never integrate it into a position. */
internal class AccelerationWindow {
    private val samples = ArrayDeque<Acceleration>()
    fun add(time: Long,x: Float,y: Float,z: Float,accuracy: Int) {
        val v = Up(x,y,z)
        if (time<=0L || accuracy<2 || sqrt(v.dot(v)) !in 9.35f..10.25f) {
            samples.clear()
            return
        }
        val last = samples.lastOrNull()
        if (last!=null && time-last.time !in 1..35_000_000L) samples.clear()
        samples.addLast(Acceleration(time,v))
        while (samples.size>32 || time-samples.first().time>180_000_000L) samples.removeFirst()
    }

    fun closest(time: Long,sensor: Int,display: Int,pose: FloatArray?,gravity: Up?): Acceleration? {
        // Camera callbacks may arrive after more recent sensor events.
        val window = samples.filter { it.time-time in -80_000_000L..20_000_000L }
        if (window.size<5 || window.last().time-window.first().time<35_000_000L) return null
        val mid = window.first().time+(window.last().time-window.first().time)/2
        if (abs(mid-time)>50_000_000L) return null
        var x=0f
        var y=0f
        var z=0f
        for (s in window) {
            x+=s.vector.x
            y+=s.vector.y
            z+=s.vector.z
        }
        val mean=Up(x/window.size,y/window.size,z/window.size)
        val norm=sqrt(mean.dot(mean))
        if (norm !in 9.35f..10.25f || gravity!=null && gravity.dot(mean)/norm < .99756f) return null
        for ((_,v) in window) {
            val delta=Up(v.x-mean.x,v.y-mean.y,v.z-mean.z)
            if (delta.dot(delta)>.35f*.35f) return null
        }
        return Acceleration(mid,mean.forJpeg(sensor,display,pose))
    }
}
