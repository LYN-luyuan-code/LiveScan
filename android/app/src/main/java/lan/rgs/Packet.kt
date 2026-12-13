package lan.rgs

import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.FloatBuffer
import java.nio.IntBuffer
import kotlin.math.abs

data class Lens(val fx: Float, val fy: Float, val cx: Float, val cy: Float) {
    fun write(b: ByteBuffer) {
        b.putFloat(fx).putFloat(fy).putFloat(cx).putFloat(cy)
    }
}

data class Depth(val time: Long, val width: Int, val height: Int, val lens: Lens,
                 val mm: ByteArray, val confidence: ByteArray? = null, val mixed: Boolean = false)

fun hybrid(raw: Depth?, dense: Depth?): Depth? {
    if (dense == null) return raw
    if (raw == null || raw.time != dense.time || raw.width != dense.width ||
        raw.height != dense.height || raw.lens != dense.lens || raw.confidence == null) return dense
    val out = dense.mm.copyOf()
    val confidence = ByteArray(raw.confidence.size)
    var reliable = 0
    for (i in confidence.indices) {
        val p = i*2
        val c = raw.confidence[i].toInt() and 255
        if (c >= 160 && (raw.mm[p].toInt() != 0 || raw.mm[p+1].toInt() != 0)) {
            out[p] = raw.mm[p]
            out[p+1] = raw.mm[p+1]
            confidence[i] = c.toByte()
            reliable++
        } else if (out[p].toInt() != 0 || out[p+1].toInt() != 0) confidence[i] = 110
    }
    return if (reliable == 0) dense else dense.copy(mm=out,confidence=confidence,mixed=true)
}

data class Feature(val id: Int, val x: Float, val y: Float, val z: Float, val confidence: Float) {
    fun valid() = abs(x) <= 1000f && abs(y) <= 1000f && abs(z) <= 1000f && confidence in .5f..1f
}
data class World(val id: Long, val translation: FloatArray, val rotation: FloatArray,
                 val cloudTime: Long = 0, val features: List<Feature> = emptyList())

fun selectFeatures(ids: IntBuffer, points: FloatBuffer): List<Feature> {
    if (points.remaining() != ids.remaining()*4) return emptyList()
    val best = HashMap<Int,Feature>()
    while (ids.hasRemaining()) {
        val p = Feature(ids.get(),points.get(),points.get(),points.get(),points.get())
        if (p.valid() && (best[p.id]?.confidence ?: 0f) < p.confidence) best[p.id] = p
    }
    return best.values.sortedByDescending { it.confidence }.take(1024)
}

private fun validPose(t: FloatArray, q: FloatArray) =
    t.size == 3 && q.size == 4 && t.all { abs(it) <= 1000f } &&
        q.fold(0f) { n, x -> n+x*x } in .99f..1.01f

data class Capture(val time: Long, val rgbTime: Long, val width: Int, val height: Int,
                   val lens: Lens, val translation: FloatArray, val rotation: FloatArray,
                   val depth: Depth?, val anchor: World? = null) {
    fun encode(seq: Int, jpeg: ByteArray): ByteArray {
        val a = anchor
        val header = if (a == null) 124 else 172
        require(time > 0 && rgbTime > 0 && abs(time-rgbTime) <= (if (a == null) 33_000_000L else 10_000_000L))
        require(width in 1..4096 && height in 1..4096 && width * height <= 4194304)
        require(validPose(translation,rotation) && jpeg.isNotEmpty())
        if (a != null) {
            require(a.id != 0L && validPose(a.translation,a.rotation))
            require(a.features.size <= 1024 && a.features.all { it.valid() })
            require(a.features.map { it.id }.toSet().size == a.features.size)
            require(if (a.features.isEmpty()) a.cloudTime == 0L
                else a.cloudTime > 0 && abs(a.cloudTime-time) <= 150_000_000L)
        }
        val d = depth
        if (d != null) {
            require(d.time > 0 && abs(time-d.time) <= (if (a == null) 50_000_000L else 12_000_000L))
            require(!d.mixed || a != null && d.confidence != null)
            require(d.width in 1..2048 && d.height in 1..2048 && d.width*d.height <= 1048576)
            require(d.mm.size == 2*d.width*d.height)
            require(d.confidence == null || d.confidence.size == d.width*d.height)
        }
        val dl = d?.mm?.size ?: 0
        val cl = d?.confidence?.size ?: 0
        val size = header + jpeg.size + dl + cl + (a?.features?.size ?: 0)*20
        require(size in 125..12*1024*1024)
        return ByteBuffer.allocate(size).order(ByteOrder.LITTLE_ENDIAN).apply {
            put((if (a == null) "RGS1" else "RGS2").toByteArray()).putInt(seq)
            putLong(time).putLong(rgbTime).putLong(d?.time ?: 0L)
            putInt(width).putInt(height).putInt(d?.width ?: 0).putInt(d?.height ?: 0)
            lens.write(this)
            (d?.lens ?: Lens(0f,0f,0f,0f)).write(this)
            translation.forEach { putFloat(it) }
            rotation.forEach { putFloat(it) }
            putInt(jpeg.size).putInt(dl).putInt(cl)
            putInt(if (d?.mixed == true) 3 else if (cl > 0) 2 else if (dl > 0) 1 else 0)
            if (a != null) {
                putLong(a.id).putLong(a.cloudTime)
                a.translation.forEach { putFloat(it) }
                a.rotation.forEach { putFloat(it) }
                putInt(a.features.size)
            }
            check(position() == header)
            put(jpeg)
            if (d != null) put(d.mm)
            if (d?.confidence != null) put(d.confidence)
            a?.features?.forEach {
                putInt(it.id).putFloat(it.x).putFloat(it.y).putFloat(it.z).putFloat(it.confidence)
            }
        }.array()
    }
}

// Both depth planes use the same texture-to-CPU transform, independent of view rotation.
class Registration private constructor(
    val width: Int, val height: Int, val lens: Lens,
    private val swap: Boolean, private val reverseX: Boolean, private val reverseY: Boolean
) {
    companion object {
        val probes = floatArrayOf(.25f,.25f, .75f,.25f, .25f,.75f, .75f,.75f, .5f,.5f)

        fun fromCpu(w: Int, h: Int, k: Lens, pixels: FloatArray): Registration? {
            if (pixels.size != 10 || !pixels.all { it.isFinite() }) return null
            // Fit CPU pixels = center + M * (texture_uv - 0.5) using interior samples.
            val x = pixels[8]
            val y = pixels[9]
            val a = (pixels[2]-pixels[0]) + (pixels[6]-pixels[4])
            val b = (pixels[4]-pixels[0]) + (pixels[6]-pixels[2])
            val c = (pixels[3]-pixels[1]) + (pixels[7]-pixels[5])
            val d = (pixels[5]-pixels[1]) + (pixels[7]-pixels[3])
            for (i in 0..3) {
                val u = probes[i*2]-.5f
                val v = probes[i*2+1]-.5f
                if (abs(x+a*u+b*v-pixels[i*2]) > .5f ||
                    abs(y+c*u+d*v-pixels[i*2+1]) > .5f) return null
            }
            val det = a*d-b*c
            if (abs(det) < 1f) return null
            val u = .5f + (d*(k.cx-x)-b*(k.cy-y))/det
            val v = .5f + (a*(k.cy-y)-c*(k.cx-x))/det
            if (u !in 0f..1f || v !in 0f..1f) return null
            return fromUv(w,h,floatArrayOf(u,v,u+d*k.fx/det,v-c*k.fx/det,
                u-b*k.fy/det,v+a*k.fy/det))
        }

        // Alternate measured transform for devices where texture -> CPU fails.
        // The samples are taken in the central half of the CPU image. Do not
        // infer full-FOV registration from image dimensions alone.
        fun fromImage(w: Int, h: Int, k: Lens, cpuW: Int, cpuH: Int, t: FloatArray): Registration? {
            if (cpuW <= 0 || cpuH <= 0 || t.size != 10 || t.any { it !in 0f..1f }) return null
            val a = t[2]-t[0]+t[6]-t[4]
            val b = t[4]-t[0]+t[6]-t[2]
            val c = t[3]-t[1]+t[7]-t[5]
            val d = t[5]-t[1]+t[7]-t[3]
            for (i in 0..3) {
                val x = probes[2*i]-.5f
                val y = probes[2*i+1]-.5f
                if (abs(t[8]+a*x+b*y-t[2*i])*w > .5f ||
                    abs(t[9]+c*x+d*y-t[2*i+1])*h > .5f) return null
            }
            val u = t[8]+a*(k.cx/cpuW-.5f)+b*(k.cy/cpuH-.5f)
            val v = t[9]+c*(k.cx/cpuW-.5f)+d*(k.cy/cpuH-.5f)
            if (u !in 0f..1f || v !in 0f..1f) return null
            return fromUv(w,h,floatArrayOf(u,v,u+a*k.fx/cpuW,v+c*k.fx/cpuW,
                u+b*k.fy/cpuH,v+d*k.fy/cpuH))
        }

        fun fromUv(w: Int, h: Int, uv: FloatArray): Registration? {
            if (uv.size != 6 || !uv.all { it.isFinite() }) return null
            val du = uv[2]-uv[0]
            val dv = uv[3]-uv[1]
            val eu = uv[4]-uv[0]
            val ev = uv[5]-uv[1]
            val swap = abs(dv) > abs(du)
            if (swap && (abs(du) > .002f || abs(ev) > .002f)) return null
            if (!swap && (abs(dv) > .002f || abs(eu) > .002f)) return null
            val a = if (swap) h else w
            val b = if (swap) w else h
            val fx = if (swap) dv*a else du*a
            val fy = if (swap) eu*b else ev*b
            if (abs(fx) < 1 || abs(fy) < 1) return null
            val x = uv[if (swap) 1 else 0]*a
            val y = uv[if (swap) 0 else 1]*b
            val k = Lens(abs(fx), abs(fy), if (fx < 0) a-1-x else x, if (fy < 0) b-1-y else y)
            return Registration(a,b,k,swap,fx < 0,fy < 0)
        }
    }

    fun pack(buffer: ByteBuffer, row: Int, stride: Int, bytes: Int): ByteArray {
        val input = buffer.duplicate()
        val base = input.position()
        val output = ByteArray(width*height*bytes)
        if (!swap && !reverseX && stride == bytes) {
            if (!reverseY && row == width*bytes) {
                input.get(output)
                return output
            }
            for (y in 0 until height) {
                input.position(base+(if (reverseY) height-1-y else y)*row)
                input.get(output, y*width*bytes, width*bytes)
            }
            return output
        }
        var i = 0
        for (y in 0 until height) for (x in 0 until width) {
            val u = if (reverseX) width-1-x else x
            val v = if (reverseY) height-1-y else y
            val p = base + if (swap) u*row+v*stride else v*row+u*stride
            output[i++] = input[p]
            if (bytes == 2) output[i++] = input[p+1]
        }
        return output
    }
}

fun copyPlane(buffer: ByteBuffer, row: Int, stride: Int, w: Int, h: Int,
              out: ByteArray, start: Int, step: Int) {
    val src = buffer.duplicate()
    val base = src.position()
    var dst = start
    if (stride == 1 && step == 1 && row == w) {
        src.get(out,start,w*h)
        return
    }
    for (y in 0 until h) {
        if (stride == 1 && step == 1) {
            src.position(base + y*row)
            src.get(out, dst, w)
            dst += w
        } else {
            var p = base + y*row
            repeat(w) {
                out[dst] = src[p]
                dst += step
                p += stride
            }
        }
    }
}
