package lan.rgs

import kotlin.math.abs
import kotlin.math.sqrt

internal data class Up(val x: Float,val y: Float,val z: Float) {
    fun dot(b: Up) = x*b.x+y*b.y+z*b.z
    private fun turn(degrees: Int) = when ((degrees+360)%360) {
        90 -> Up(-y,x,z)
        180 -> Up(-x,-y,z)
        270 -> Up(y,-x,z)
        else -> this
    }

    private fun nominal(sensor: Int) = Up(x,-y,-z).turn(-sensor)

    // Device axes -> raw camera axes. The quaternion is usable only when
    // its complete basis agrees with the declared rear-camera mounting.
    private fun raw(sensor: Int,q: FloatArray?): Up {
        if (q == null || q.size != 4) return nominal(sensor)
        val n = sqrt(q.fold(0f) { sum,v -> sum+v*v })
        if (n !in .99f..1.01f) return nominal(sensor)
        val a=q[0]/n
        val b=q[1]/n
        val c=q[2]/n
        val d=q[3]/n
        val i=Up(1-2*(b*b+c*c),2*(a*b+c*d),2*(a*c-b*d))
        val j=Up(2*(a*b-c*d),1-2*(a*a+c*c),2*(b*c+a*d))
        val k=Up(2*(a*c+b*d),2*(b*c-a*d),1-2*(a*a+b*b))
        if (i.dot(Up(1f,0f,0f).nominal(sensor)) < .985f ||
            j.dot(Up(0f,1f,0f).nominal(sensor)) < .985f || k.z > -.985f) return nominal(sensor)
        return Up(i.x*x+j.x*y+k.x*z,i.y*x+j.y*y+k.y*z,i.z*x+j.z*y+k.z*z)
    }

    fun forJpeg(sensor: Int,display: Int,pose: FloatArray?) =
        raw(sensor,pose).turn(RearGeometry(sensor,display).jpeg)
}

/** Owned by a single stream and camera handler. Never waits for future samples. */
internal class GravityWindow {
    private val recent=ArrayDeque<Pair<Long,Up>>()
    fun add(time: Long,x: Float,y: Float,z: Float,accuracy: Int) {
        val norm=sqrt(x*x+y*y+z*z)
        if (time<=0L || accuracy<2 || norm !in 8.5f..11f) {
            recent.clear()
            return
        }
        val up=Up(x/norm,y/norm,z/norm)
        val last=recent.lastOrNull()
        if (last != null && (time-last.first !in 1..100_000_000L ||
                up.dot(last.second) <= .9961947f)) recent.clear()
        recent.addLast(time to up)
        if (recent.size>12) recent.removeFirst()
    }
    fun closest(time: Long): Up? {
        if (recent.size<2) return null
        return recent.minBy { abs(it.first-time) }.takeIf { abs(it.first-time)<=80_000_000L }?.second
    }
}
