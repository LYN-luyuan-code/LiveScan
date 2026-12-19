package lan.rgs

/** Rear sensor output, with displayDegrees taken from Display.rotation. */
internal class RearGeometry(private val sensor: Int, displayDegrees: Int) {
    val jpeg = (sensor+360-displayDegrees)%360
    // TextureView automatically rotates the buffer into natural display orientation.
    val texture = -displayDegrees

    fun previewScale(w: Int,h: Int,viewW: Int,viewH: Int): Pair<Float,Float> {
        val naturalW = if (sensor%180==0) w else h
        val naturalH = if (sensor%180==0) h else w
        val outW = if (jpeg%180==0) w else h
        val outH = if (jpeg%180==0) h else w
        val scale = minOf(viewW.toFloat()/outW,viewH.toFloat()/outH)
        return naturalW*scale/viewW to naturalH*scale/viewH
    }
}

// CONTROL_ZOOM_RATIO is applied before the reported post-zoom scaler crop.
// Never use this in addition to a legacy SCALER_CROP_REGION zoom.
internal fun Lens.zoom(w: Int,h: Int,z: Float): Lens {
    val mx = (w-1)*.5f
    val my = (h-1)*.5f
    return Lens(fx*z,fy*z,mx+(cx-mx)*z,my+(cy-my)*z)
}

internal fun zoomStops(min: Float,max: Float): List<Float> {
    if (!min.isFinite() || !max.isFinite() || min <= 0 || min > 1 || max < 1) return emptyList()
    return buildList {
        if (min < .999f) add(min)
        for (v in listOf(2f,3f,5f)) if (v <= max) add(v)
        if (max in 1.01f..<2f) add(max)
    }
}
