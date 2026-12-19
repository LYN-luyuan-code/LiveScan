package lan.rgs

import java.nio.ByteBuffer
import java.nio.ByteOrder

data class Lens(val fx: Float, val fy: Float, val cx: Float, val cy: Float) {
    fun valid(w: Int,h: Int) = fx in minOf(w,h)*.1f..100000f &&
        fy in minOf(w,h)*.1f..100000f &&
        cx >= 0f && cx < w && cy >= 0f && cy < h

    // Pixel-centre convention. The stream is centre-cropped to its aspect
    // within the per-frame scaler crop, then sampled at the requested size.
    fun crop(left: Int, top: Int, width: Int, height: Int, w: Int, h: Int): Lens {
        require(width > 0 && height > 0 && w > 0 && h > 0)
        val s = maxOf(w.toFloat()/width,h.toFloat()/height)
        return Lens(fx*s,fy*s,(cx+.5f-left-width*.5f)*s+(w-1)*.5f,
            (cy+.5f-top-height*.5f)*s+(h-1)*.5f)
    }

    fun rotate(w: Int,h: Int,degrees: Int): Lens = when (degrees) {
        0 -> this
        90 -> Lens(fy,fx,h-1-cy,cx)
        180 -> Lens(fx,fy,w-1-cx,h-1-cy)
        270 -> Lens(fy,fx,cy,w-1-cx)
        else -> error("Invalid orientation")
    }
}

data class Capture(val time: Long, val width: Int, val height: Int, val lens: Lens) {
    fun encode(seq: Int,jpeg: ByteArray): ByteArray {
        require(time > 0 && width in 64..4096 && height in 64..4096 && width*height <= 4194304)
        require(lens.valid(width,height))
        require(jpeg.size in 4..(12*1024*1024-44))
        require(jpeg[0] == 0xff.toByte() && jpeg[1] == 0xd8.toByte())
        return ByteBuffer.allocate(44+jpeg.size).order(ByteOrder.LITTLE_ENDIAN).apply {
            putInt(0x33534752)
            putInt(seq).putLong(time).putInt(width).putInt(height)
            putFloat(lens.fx).putFloat(lens.fy).putFloat(lens.cx).putFloat(lens.cy)
            putInt(jpeg.size).put(jpeg)
        }.array()
    }
}
