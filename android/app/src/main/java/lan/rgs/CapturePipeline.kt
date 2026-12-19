package lan.rgs

import java.nio.ByteBuffer

internal fun estimateLens(w: Int,h: Int,mmW: Float,mmH: Float,focal: Float): Lens {
    require(mmW > 0 && mmH > 0 && focal > 0)
    return Lens(focal*w/mmW,focal*h/mmH,(w-1)*.5f,(h-1)*.5f)
}

internal class CaptureGate {
    private var last = 0L
    fun accept(time: Long): Boolean {
        if (time <= last) return false
        last = time
        return true
    }
}

// The handler snapshots only an eligible image. The JPEG worker holds this
// reusable buffer exclusively until its send or drop completes.
internal class CameraPixels(val width: Int,val height: Int) {
    private val area = width*height
    private val planes = arrayOf(ByteArray(area),ByteArray(area/4),ByteArray(area/4))
    private val output = ByteArray(area*3/2)
    private var rowBuffer = ByteArray(width)

    init { require(width%2 == 0 && height%2 == 0) }

    fun copy(index: Int, buffer: ByteBuffer, rowStride: Int, stride: Int) {
        val w = if (index == 0) width else width/2
        val h = if (index == 0) height else height/2
        val target = planes[index]
        val src = buffer.duplicate()
        val base = src.position()
        val span = (w-1)*stride+1
        require(stride >= 1 && rowStride >= span && src.remaining() >= (h-1)*rowStride+span)
        if (stride == 1 && rowStride == w) {
            src.get(target)
            return
        }
        if (span > rowBuffer.size) rowBuffer = ByteArray(span)
        var dst = 0
        for (y in 0 until h) {
            src.position(base+y*rowStride)
            if (stride == 1) src.get(target,y*w,w)
            else {
                src.get(rowBuffer,0,span)
                for (x in 0 until w) target[dst++] = rowBuffer[x*stride]
            }
        }
    }

    // Rotate on the original Y and half-resolution U/V grids, producing NV21.
    fun oriented(degrees: Int): ByteArray {
        for (i in planes.indices) {
            val src = planes[i]
            val step = if (i == 0) 1 else 2
            val w = width/step
            val h = height/step
            val origin = if (i == 0) 0 else area+2-i
            val first: Int
            val dx: Int
            val dy: Int
            when (degrees) {
                0 -> { first=0; dx=1; dy=w }
                90 -> { first=h-1; dx=h; dy=-1 }
                180 -> { first=w*h-1; dx=-1; dy=-w }
                270 -> { first=(w-1)*h; dx=-h; dy=1 }
                else -> error("Invalid orientation")
            }
            var p = 0
            for (y in 0 until h) {
                var dst = origin+(first+y*dy)*step
                repeat(w) {
                    output[dst] = src[p++]
                    dst += dx*step
                }
            }
        }
        return output
    }
}
