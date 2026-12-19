package lan.rgs

import android.graphics.ImageFormat
import android.graphics.Rect
import android.graphics.SurfaceTexture
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraManager
import android.os.Build
import android.util.Size
import java.util.Locale
import kotlin.math.abs
import kotlin.math.roundToInt

internal data class CameraOption(
    val id: String,
    val physical: String?,
    val cc: CameraCharacteristics,
    val label: String,
    val short: String,
    val image: Size,
    val display: Size,
    val zoom: Float = 1f,
    val digital: Rect? = null,
    val front: CameraOption? = null
)

internal fun rearCameras(manager: CameraManager): List<CameraOption> {
    val result = mutableListOf<CameraOption>()
    val public = manager.cameraIdList.toList()
    fun read(id: String) = runCatching { manager.getCameraCharacteristics(id) }.getOrNull()
    fun descriptor(id: String, physical: String?, cc: CameraCharacteristics): CameraOption? {
        if (cc.get(CameraCharacteristics.LENS_FACING) != CameraCharacteristics.LENS_FACING_BACK) return null
        val config = cc.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP) ?: return null
        val previews = config.getOutputSizes(SurfaceTexture::class.java)
            ?.filter { it.width <= 1920 && it.height <= 1440 } ?: return null
        val pairs = config.getOutputSizes(ImageFormat.YUV_420_888)?.filter {
            it.width in 64..1920 && it.height in 64..1440 && it.width%2 == 0 && it.height%2 == 0
        }?.mapNotNull { s ->
            val display = previews.filter { it.width*s.height == s.width*it.height }
                .minByOrNull { abs(it.width-s.width) } ?: return@mapNotNull null
            s to display
        } ?: return null
        val (size,display) = pairs.minByOrNull { (s,_) ->
            abs(s.width-640)+abs(s.height-480)
        } ?: return null
        val chip = cc.get(CameraCharacteristics.SENSOR_INFO_PHYSICAL_SIZE)
        val mm = cc.get(CameraCharacteristics.LENS_INFO_AVAILABLE_FOCAL_LENGTHS)?.firstOrNull()
        val equivalent = if (chip != null && chip.width>0 && mm != null && mm>0)
            (mm*36/chip.width).roundToInt() else null
        val kind = when {
            equivalent == null -> "后摄"
            equivalent < 19 -> "超广角"
            equivalent < 35 -> "广角"
            equivalent < 50 -> "标准"
            else -> "长焦"
        }
        val route = if (physical != null) "物理 ID $physical" else "后摄 ID $id"
        val text = if (equivalent != null) "$kind · 约 ${equivalent}mm 等效" else kind
        val short = if (equivalent != null) "${equivalent}mm" else "#${physical ?: id}"
        return CameraOption(id,physical,cc,"$text · $route",short,size,display)
    }

    val seen = mutableSetOf<String>()
    for (id in public) {
        val cc = read(id) ?: continue
        val entry = runCatching { descriptor(id,null,cc) }.getOrNull() ?: continue
        result.add(entry)
        if (Build.VERSION.SDK_INT >= 28) {
            for (physical in cc.physicalCameraIds.sorted()) {
                if (physical in public || !seen.add(physical)) continue
                val lens = read(physical) ?: continue
                runCatching { descriptor(id,physical,lens) }.getOrNull()?.let { result.add(it) }
            }
        }
    }
    val base = result.firstOrNull() ?: return result
    result[0] = base.copy(label="默认 · ${base.label}",short="1×")
    // Only use public IDs in an advertised concurrent set. Opposite-facing
    // physical IDs of a logical camera do not establish concurrent support.
    if (Build.VERSION.SDK_INT>=30) {
        val sets = runCatching { manager.concurrentCameraIds }.getOrDefault(emptySet())
        fun realtime(cc: CameraCharacteristics) =
            cc.get(CameraCharacteristics.SENSOR_INFO_TIMESTAMP_SOURCE) ==
                CameraCharacteristics.SENSOR_INFO_TIMESTAMP_SOURCE_REALTIME
        val backs = result.filter { it.physical==null && realtime(it.cc) &&
            it.image.width<=1280 && it.image.height<=960 && it.display.width<=1280 && it.display.height<=960 }
        for (id in public) {
            val front = read(id) ?: continue
            if (front.get(CameraCharacteristics.LENS_FACING) != CameraCharacteristics.LENS_FACING_FRONT ||
                !realtime(front)) continue
            val back = backs.firstOrNull { b -> sets.any { b.id in it && id in it } } ?: continue
            val size = front.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP)
                ?.getOutputSizes(ImageFormat.YUV_420_888)?.filter {
                    it.width in 64..1280 && it.height in 64..960 && it.width%2==0 && it.height%2==0
                }?.minByOrNull { abs(it.width-640)+abs(it.height-480) } ?: continue
            val other = CameraOption(id,null,front,"前摄","前摄",size,size)
            result.add(1,back.copy(label="前后双摄 · 同时建模",short="双摄",front=other))
            break
        }
    }
    val cc = base.cc
    val ratios = if (Build.VERSION.SDK_INT >= 30)
        cc.get(CameraCharacteristics.CONTROL_ZOOM_RATIO_RANGE) else null
    val max = cc.get(CameraCharacteristics.SCALER_AVAILABLE_MAX_DIGITAL_ZOOM) ?: 1f
    val active = cc.get(CameraCharacteristics.SENSOR_INFO_ACTIVE_ARRAY_SIZE)
    for (z in zoomStops(ratios?.lower ?: 1f,ratios?.upper ?: max)) {
        val factor = String.format(Locale.ROOT,"%.2f",z).trimEnd('0').trimEnd('.')+"×"
        if (ratios != null) {
            val type = if (z < 1) "广角" else "放大"
            result.add(base.copy(label="$factor $type · 系统变焦（可含数码）",short=factor,zoom=z))
        } else if (active != null) {
            val l = ((1-1/z)*active.width()/2).toInt()
            val t = ((1-1/z)*active.height()/2).toInt()
            result.add(base.copy(label="$factor 数码裁剪",short=factor,
                digital=Rect(l,t,active.width()-l,active.height()-t)))
        }
    }
    return result
}
