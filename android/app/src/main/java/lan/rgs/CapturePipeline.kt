package lan.rgs

import java.nio.ByteBuffer
import java.nio.FloatBuffer
import java.nio.IntBuffer
import kotlin.math.abs

// The camera thread bulk-copies planes while the ARCore Image is valid.
// Chroma interleave and point selection run after release, on the JPEG worker.
// Exactly one capture owns these reusable buffers until encoding completes.
internal class ChromaPlane {
    private var bytes = ByteArray(0)
    private var stride = 0
    private var span = 0
    private var width = 0
    private var height = 0

    fun snapshot(input: ByteBuffer, row: Int, step: Int, w: Int, h: Int) {
        require(step > 0 && w > 0 && h > 0)
        stride = step
        width = w
        height = h
        span = (w-1)*step+1
        require(row >= span && input.remaining() >= (h-1)*row+span)
        if (bytes.size < span*h) bytes = ByteArray(span*h)
        val src = input.duplicate()
        val base = src.position()
        if (row == span) src.get(bytes,0,span*h)
        else for (y in 0 until h) {
            src.position(base+y*row)
            src.get(bytes,y*span,span)
        }
    }

    fun interleave(output: ByteArray, start: Int) {
        var dst = start
        for (y in 0 until height) {
            var p = y*span
            for (x in 0 until width) {
                output[dst] = bytes[p]
                p += stride
                dst += 2
            }
        }
    }
}

internal class CloudSnapshot {
    private var ids = IntArray(0)
    private var points = FloatArray(0)
    private var count = 0
    private var time = 0L

    fun clear() { count = 0 }

    fun snapshot(frameTime: Long, timestamp: Long, names: IntBuffer, xyzc: FloatBuffer) {
        clear()
        val n = names.remaining()
        if (timestamp <= 0 || abs(timestamp-frameTime) > 150_000_000L ||
            n == 0 || xyzc.remaining() != 4*n) return
        if (n > ids.size) {
            val capacity = Integer.highestOneBit(n) shl 1
            ids = IntArray(capacity)
            points = FloatArray(4*capacity)
        }
        names.get(ids,0,n)
        xyzc.get(points,0,n*4)
        time = timestamp
        count = n
    }

    fun attach(world: World): World {
        if (count == 0) return world
        val features = selectFeatures(IntBuffer.wrap(ids,0,count),FloatBuffer.wrap(points,0,count*4))
        return if (features.isEmpty()) world else world.copy(cloudTime=time,features=features)
    }
}

internal class CaptureGate {
    private var lastRgb = 0L
    private var lastDepth = 0L
    private var lastAttempt = 0L

    fun reset() {
        lastRgb = 0
        lastDepth = 0
        lastAttempt = 0
    }

    fun probe(time: Long): Boolean {
        if (time <= lastAttempt) return false
        lastAttempt = time
        return true
    }

    fun issue(frame: Long, depth: Long): String? = when {
        depth <= 0 -> "无时间戳"
        depth <= lastDepth -> "重复深度"
        abs(depth-frame) > 12_000_000L -> "时差 ${abs(depth-frame)/1_000_000} ms"
        else -> null
    }

    // Check for depth on each new frame even when RGB-only uploads are limited.
    fun allow(time: Long, measured: Boolean) =
        measured || lastRgb == 0L || time-lastRgb >= 250_000_000L

    fun accepted(time: Long, depth: Long?) {
        lastRgb = time
        if (depth != null) lastDepth = depth
    }
}
