package lan.rgs

import java.nio.ByteBuffer

/** A view of a YUV plane, valid only until the camera callback closes the image. */
internal class PreviewPlane(val data: ByteBuffer, private val row: Int, private val step: Int) {
    private val offset = data.position()
    operator fun get(x: Int,y: Int) = data.get(offset+y*row+x*step).toInt() and 255
}

internal data class PreviewRgb(val width: Int, val height: Int, val colors: IntArray)

// Downsample *before* conversion. This only reads the current image, without
// sharing buffers with JPEG upload or changing the image planes' positions.
internal fun localRgb(w: Int,h: Int,angle: Int,edge: Int,
                      y: PreviewPlane,u: PreviewPlane,v: PreviewPlane): PreviewRgb {
    val step = (maxOf(w,h)+edge-1)/edge
    val cols = (w+step-1)/step
    val rows = (h+step-1)/step
    val width = if (angle%180==0) cols else rows
    val height = if (angle%180==0) rows else cols
    val colors = IntArray(width*height)
    for (j in 0 until rows) {
        val sy = j*step
        for (i in 0 until cols) {
            val sx = i*step
            val light = 298*(y[sx,sy]-16)+128
            val cb = u[sx/2,sy/2]-128
            val cr = v[sx/2,sy/2]-128
            val red = ((light+409*cr) shr 8).coerceIn(0,255)
            val green = ((light-100*cb-208*cr) shr 8).coerceIn(0,255)
            val blue = ((light+516*cb) shr 8).coerceIn(0,255)
            val index = when (angle) {
                0 -> j*cols+i
                90 -> i*rows+rows-1-j
                180 -> colors.lastIndex-(j*cols+i)
                270 -> (cols-1-i)*rows+j
                else -> error("Invalid rotation")
            }
            colors[index] = (255 shl 24) or (red shl 16) or (green shl 8) or blue
        }
    }
    return PreviewRgb(width,height,colors)
}

internal class LocalPreviewGate(private val intervalMs: Long) {
    private var next = 0L
    fun accept(nowMs: Long): Boolean {
        if (nowMs<next) return false
        next = nowMs+intervalMs
        return true
    }
}

/** Camera handler only. Switching can otherwise race asynchronous Camera2 close. */
internal class CameraCloseGate<T> {
    private val releasing = mutableSetOf<T>()
    private var next: (() -> Unit)? = null

    fun closing(stream: T) { releasing.add(stream) }
    fun closed(stream: T) {
        releasing.remove(stream)
        if (releasing.isEmpty()) {
            val ready = next
            next = null
            ready?.invoke()
        }
    }
    fun afterClose(start: () -> Unit) {
        next = null
        if (releasing.isEmpty()) start() else next = start
    }
    fun cancel() { next = null }
}
