package lan.rgs

import android.annotation.SuppressLint
import android.graphics.Bitmap
import android.graphics.ImageFormat
import android.graphics.Matrix
import android.graphics.Rect
import android.graphics.SurfaceTexture
import android.graphics.YuvImage
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.hardware.camera2.*
import android.hardware.camera2.params.OutputConfiguration
import android.media.ImageReader
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.util.Size
import android.view.Surface
import android.view.TextureView
import java.io.ByteArrayOutputStream
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean


/** Camera state and image acquisition are confined to one handler. */
internal class PhoneCamera(private val preview: TextureView, private val link: Link,
                           private val thumbnail: (Bitmap?) -> Unit) :
    TextureView.SurfaceTextureListener {
    private val manager = preview.context.getSystemService(CameraManager::class.java)
    private val sensors = preview.context.getSystemService(SensorManager::class.java)
    private val thread = HandlerThread("camera").apply { start() }
    private val handler = Handler(thread.looper)
    private val encoder = Executors.newSingleThreadExecutor()
    private val busy = AtomicBoolean()
    private val closing = CameraCloseGate<CameraDevice>()
    private var waiting: SurfaceTexture? = null
    private val jpeg = ByteArrayOutputStream(96*1024)
    @Volatile private var current: Stream? = null
    @Volatile private var rotation = 0
    @Volatile var status = "等待后置相机"
        private set
    @Volatile var hasFlash = false
        private set
    @Volatile var torch = false
        private set

    private data class Pending(val token: Long,val frame: Capture,val angle: Int,val display: Int)
    @Volatile private var active = false
    private var previewSize: Size? = null
    private var sensor = 0
    @Volatile var cameras: List<CameraOption> = emptyList()
        private set
    @Volatile var selected: CameraOption? = null
        private set
    @Volatile var changing = false
        private set
    @Volatile var notice: String? = null

    init {
        preview.isOpaque = false
        preview.surfaceTextureListener = this
    }

    fun select(option: CameraOption): Boolean {
        if (!active || changing || !link.canChangeLens() || option !in cameras) return false
        val texture = preview.surfaceTexture ?: return false
        changing = true
        preview.alpha = 0f
        handler.post {
            current?.stop()
            selected = option
            start(texture)
        }
        return true
    }

    fun resume() {
        active = true
        updateRotation()
        preview.surfaceTexture?.let { open(it) }
    }

    fun pause() {
        active = false
        thumbnail(null)
        handler.post {
            waiting = null
            closing.cancel()
            current?.stop()
            changing = false
        }
    }

    fun close() {
        preview.surfaceTextureListener = null
        pause()
        handler.post {
            encoder.shutdown()
            thread.quitSafely()
        }
    }

    fun toggleTorch() {
        handler.post { if (hasFlash) current?.request(!torch) }
    }

    override fun onSurfaceTextureAvailable(texture: SurfaceTexture,w: Int,h: Int) {
        if (active) open(texture)
    }
    override fun onSurfaceTextureDestroyed(texture: SurfaceTexture): Boolean {
        handler.post {
            if (waiting===texture) {
                waiting=null
                closing.cancel()
            }
            current?.takeIf { it.texture === texture }?.stop()
            texture.release()
        }
        return false
    }
    override fun onSurfaceTextureSizeChanged(texture: SurfaceTexture,w: Int,h: Int) = transform()
    override fun onSurfaceTextureUpdated(texture: SurfaceTexture) = Unit

    fun updateRotation() {
        val next = (preview.display?.rotation ?: 0)*90
        if (next != rotation) {
            rotation = next
            transform()
        }
    }

    private fun transform() {
        val size = previewSize ?: return
        val w = preview.width.toFloat()
        val h = preview.height.toFloat()
        if (w <= 0 || h <= 0) return
        val geometry = RearGeometry(sensor,rotation)
        val (sx,sy) = geometry.previewScale(size.width,size.height,preview.width,preview.height)
        preview.setTransform(Matrix().apply {
            setScale(sx,sy,w/2,h/2)
            postRotate(geometry.texture.toFloat(),w/2,h/2)
        })
    }

    private fun open(texture: SurfaceTexture) {
        handler.post {
            if (current?.texture === texture || waiting===texture) return@post
            current?.stop()
            start(texture)
        }
    }

    private fun start(texture: SurfaceTexture) {
        if (!active) return
        waiting = texture
        status = "正在切换镜头"
        closing.afterClose {
            if (active && waiting===texture) {
                waiting = null
                openStreams(texture)
            }
        }
        if (waiting===texture) handler.postDelayed({
            if (waiting===texture) {
                closing.cancel()
                waiting = null
                changing = false
                status = "旧镜头仍被占用，请稍后点开始重试"
            }
        },4000)
    }

    private fun openStreams(texture: SurfaceTexture) {
        status = if (selected?.front!=null) "正在打开前后摄" else "正在打开后摄"
        try {
            if (cameras.isEmpty()) cameras = rearCameras(manager)
            val option = selected ?: cameras.firstOrNull()
            if (option == null) {
                changing = false
                status = "未找到支持的后置相机"
                return
            }
            selected = option
            val stream = Stream(texture,option)
            current = stream
            val front = option.front?.let { Stream(texture,it,stream) }
            stream.secondary = front
            stream.open(option.id)
            front?.open(front.option.id)
            handler.postDelayed({
                if (current === stream && (!stream.received || front?.received==false))
                    stream.failed(if (!stream.received) "后摄未出图" else "前摄未出图")
            },4000)
        } catch (_: Exception) {
            val stream = current
            if (stream != null) stream.failed(if (stream.secondary!=null) "无法同时打开前后摄" else "无法打开后摄")
            else {
                changing = false
                status = "无法打开后摄，请检查权限和占用后点开始重试"
            }
        }
    }

    private inner class Stream(val texture: SurfaceTexture, val option: CameraOption,
                               val primary: Stream? = null) {
        var secondary: Stream? = null
        private val owner get() = primary ?: this
        private fun attached() = current === owner && active
        private var pending: Pending? = null
        private var streamId = android.os.SystemClock.elapsedRealtimeNanos()
        private var lastDisplay = -1
        private val previewGate = LocalPreviewGate(125)
        private val previewQueued = AtomicBoolean()
        val cc = option.cc
        var received = false
        fun failed(message: String) {
            if (primary!=null) return primary.failed("前摄 · $message")
            if (current !== this) return
            stop("$message，请点开始重试")
            if (option != cameras.firstOrNull()) {
                notice = if (option.front!=null) "双摄失败 · $message，已切回后摄"
                    else "此焦段不可用，已切回默认后摄"
                if (option.front==null) cameras = cameras.filter { it != option }
                selected = cameras.firstOrNull()
                start(texture)
            } else changing = false
        }
        private val orientation = cc.get(CameraCharacteristics.SENSOR_ORIENTATION) ?: if (primary==null) 90 else 270
        private val flash = primary==null && cc.get(CameraCharacteristics.FLASH_INFO_AVAILABLE) == true
        private val gate = CaptureGate()
        private val gravity = GravityWindow()
        private val acceleration = AccelerationWindow()
        private val pose = if (Build.VERSION.SDK_INT >= 28 &&
            cc.get(CameraCharacteristics.LENS_POSE_REFERENCE) != CameraMetadata.LENS_POSE_REFERENCE_UNDEFINED)
            cc.get(CameraCharacteristics.LENS_POSE_ROTATION) else null
        private val listener = object : SensorEventListener {
            override fun onAccuracyChanged(sensor: Sensor,accuracy: Int) = Unit
            override fun onSensorChanged(event: SensorEvent) {
                if (current !== this@Stream || event.values.size<3) return
                val v = event.values
                if (event.sensor.type==Sensor.TYPE_ACCELEROMETER)
                    acceleration.add(event.timestamp,v[0],v[1],v[2],event.accuracy)
                else gravity.add(event.timestamp,v[0],v[1],v[2],event.accuracy)
            }
        }

        private fun listenForGravity() {
            if (cc.get(CameraCharacteristics.SENSOR_INFO_TIMESTAMP_SOURCE) !=
                CameraMetadata.SENSOR_INFO_TIMESTAMP_SOURCE_REALTIME) return
            for (type in listOf(Sensor.TYPE_ACCELEROMETER,Sensor.TYPE_GRAVITY)) {
                runCatching {
                    sensors.getDefaultSensor(type)?.let {
                        sensors.registerListener(listener,it,SensorManager.SENSOR_DELAY_GAME,handler)
                    }
                }
            }
        }
        private var device: CameraDevice? = null
        private var session: CameraCaptureSession? = null
        private var surface: Surface? = null
        private var reader: ImageReader? = null
        private lateinit var pixels: CameraPixels
        private lateinit var calibration: StreamCalibration
        private val lenses = LinkedHashMap<Long,Lens>()
        private lateinit var latest: Lens
        private var torchError = false

        @SuppressLint("MissingPermission")
        fun open(id: String) {
            val size = option.image
            val display = option.display
            if (primary==null) {
                texture.setDefaultBufferSize(display.width,display.height)
                surface = Surface(texture)
                preview.post {
                    if (attached()) {
                        previewSize = display
                        sensor = orientation
                        transform()
                    }
                }
            }
            pixels = CameraPixels(size.width,size.height)
            calibration = StreamCalibration(option)
            latest = calibration.lens(null)
            reader = ImageReader.newInstance(size.width,size.height,ImageFormat.YUV_420_888,3)
            reader!!.setOnImageAvailableListener({ receive(it) },handler)
            manager.openCamera(id,object : CameraDevice.StateCallback() {
                @Suppress("DEPRECATION")
                override fun onOpened(camera: CameraDevice) {
                    if (!attached()) return camera.close()
                    device = camera
                    val front = owner.secondary
                    // Camera2 requires opening all devices before the first session.
                    if (owner.device==null || front!=null && front.device==null) return
                    try {
                        owner.configure()
                        front?.configure()
                    } catch (_: Exception) { failed("无法创建并发或预览会话") }
                }
                override fun onClosed(camera: CameraDevice) {
                    closing.closed(camera)
                }
                override fun onDisconnected(camera: CameraDevice) {
                    camera.close()
                    failed("相机已断开")
                }
                override fun onError(camera: CameraDevice,code: Int) {
                    camera.close()
                    failed("相机不可用（$code）")
                }
            },handler)
        }

        @Suppress("DEPRECATION")
        private fun configure() {
            val camera = device ?: return
            val surfaces = listOfNotNull(surface,reader!!.surface)
            if (Build.VERSION.SDK_INT>=28 && (option.physical!=null || primary!=null)) {
                val outputs = surfaces.map { output -> OutputConfiguration(output).apply {
                    if (option.physical!=null) setPhysicalCameraId(option.physical)
                    if (Build.VERSION.SDK_INT>=33) setMirrorMode(OutputConfiguration.MIRROR_MODE_NONE)
                } }
                camera.createCaptureSessionByOutputConfigurations(outputs,configured,handler)
            } else camera.createCaptureSession(surfaces,configured,handler)
        }

        private val configured = object : CameraCaptureSession.StateCallback() {
            override fun onConfigured(s: CameraCaptureSession) {
                if (!attached()) return s.close()
                session = s
                if (primary==null) listenForGravity()
                request(false)
            }
            override fun onConfigureFailed(s: CameraCaptureSession) {
                s.close()
                failed("相机不支持此预览配置")
            }
        }

        fun request(on: Boolean) {
            val s = session ?: return
            try {
                val request = device!!.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW).apply {
                    surface?.let { addTarget(it) }
                    addTarget(reader!!.surface)
                    option.digital?.let { set(CaptureRequest.SCALER_CROP_REGION,it) }
                    if (Build.VERSION.SDK_INT >= 30 && option.zoom != 1f)
                        set(CaptureRequest.CONTROL_ZOOM_RATIO,option.zoom)
                    set(CaptureRequest.CONTROL_MODE,CameraMetadata.CONTROL_MODE_AUTO)
                    set(CaptureRequest.CONTROL_AE_MODE,CameraMetadata.CONTROL_AE_MODE_ON)
                    val modes = cc.get(CameraCharacteristics.CONTROL_AF_AVAILABLE_MODES) ?: intArrayOf()
                    val af = listOf(CameraMetadata.CONTROL_AF_MODE_CONTINUOUS_VIDEO,
                        CameraMetadata.CONTROL_AF_MODE_CONTINUOUS_PICTURE).firstOrNull { it in modes }
                    if (af != null) set(CaptureRequest.CONTROL_AF_MODE,af)
                    set(CaptureRequest.CONTROL_VIDEO_STABILIZATION_MODE,CameraMetadata.CONTROL_VIDEO_STABILIZATION_MODE_OFF)
                    if (Build.VERSION.SDK_INT >= 31 &&
                        cc.get(CameraCharacteristics.SCALER_AVAILABLE_ROTATE_AND_CROP_MODES)
                            ?.contains(CameraMetadata.SCALER_ROTATE_AND_CROP_NONE) == true)
                        set(CaptureRequest.SCALER_ROTATE_AND_CROP,CameraMetadata.SCALER_ROTATE_AND_CROP_NONE)
                    if (flash) set(CaptureRequest.FLASH_MODE,if (on) CameraMetadata.FLASH_MODE_TORCH
                        else CameraMetadata.FLASH_MODE_OFF)
                }.build()
                s.setRepeatingRequest(request,metadata,handler)
                if (primary!=null) return
                torch = on
                hasFlash = flash && !torchError
                status = "后摄 · 自动曝光"
            } catch (_: Exception) {
                if (on) {
                    torchError = true
                    request(false)
                } else failed("预览失败")
            }
        }

        private val metadata = object : CameraCaptureSession.CaptureCallback() {
            override fun onCaptureCompleted(s: CameraCaptureSession,r: CaptureRequest,result: TotalCaptureResult) {
                if (!attached()) return
                @Suppress("DEPRECATION")
                val measured = if (Build.VERSION.SDK_INT >= 28 && option.physical != null)
                    result.physicalCameraResults[option.physical] ?: return else result
                val time = measured.get(CaptureResult.SENSOR_TIMESTAMP) ?: return
                latest = calibration.lens(measured)
                lenses[time] = latest
                if (lenses.size > 6) lenses.remove(lenses.keys.first())
            }
        }

        // Show the local camera before network negotiation, pair matching, and
        // compression. Closing the Image never invalidates a posted bitmap.
        private fun showLocal(image: android.media.Image, angle: Int, display: Int) {
            if (previewQueued.get() || !previewGate.accept(android.os.SystemClock.uptimeMillis())) return
            val p = image.planes.map { PreviewPlane(it.buffer,it.rowStride,it.pixelStride) }
            val rgb = localRgb(image.width,image.height,angle,192,p[0],p[1],p[2])
            val bitmap = Bitmap.createBitmap(rgb.colors,rgb.width,rgb.height,Bitmap.Config.ARGB_8888)
            previewQueued.set(true)
            val posted = preview.post {
                try {
                    if (attached() && display==rotation) thumbnail(bitmap)
                } finally {
                    previewQueued.set(false)
                }
            }
            if (!posted) previewQueued.set(false)
        }

        private fun receive(source: ImageReader) {
            if (!attached()) return
            try {
                source.acquireLatestImage()?.use { image ->
                    val time = image.timestamp
                    val k = lenses.remove(time) ?: latest
                    val display = rotation
                    val angle = if (primary==null) RearGeometry(orientation,display).jpeg
                        else frontAngle(orientation,display)
                    if (primary!=null) showLocal(image,angle,display)
                    if (!received) {
                        received = true
                        if (owner.received && owner.secondary?.received!=false) {
                            changing = false
                            preview.post { if (attached()) preview.alpha = 1f }
                        }
                    }
                    if (!gate.accept(time)) return
                    val w = if (angle%180 == 0) image.width else image.height
                    val h = if (angle%180 == 0) image.height else image.width
                    val lens = k.rotate(image.width,image.height,angle)
                    if (primary==null) {
                        val label = if (torchError) "补光不可用" else "自动曝光"
                        val name = when (secondary?.received) {
                            true -> "前后摄已出图"
                            false -> "等待前摄出图"
                            null -> option.short
                        }
                        status = "$name · $label · ${w}×$h · f≈${lens.fx.toInt()} px"
                    }
                    // Both reusable pixel buffers are read-only during JPEG encoding.
                    if (busy.get() || primary!=null && !link.wantsPair()) return
                    val token = link.ticket() ?: return
                    if (primary==null && pending!=null) {
                        dispatch(true)
                        if (busy.get()) return
                    }
                    image.planes.forEachIndexed { i,p ->
                        pixels.copy(i,p.buffer,p.rowStride,p.pixelStride)
                    }
                    val next = Pending(token,Capture(time,w,h,lens),angle,display)
                    pending = next
                    owner.dispatch(false)
                    if (primary==null && pending===next) handler.postDelayed({
                        if (attached() && pending===next) dispatch(true)
                    },36)
                }
            } catch (_: Exception) {
                failed("读取相机失败")
            }
        }

        private fun encode(item: Pending): Encoded {
            val w=item.frame.width
            val h=item.frame.height
            jpeg.reset()
            val yuv=YuvImage(pixels.oriented(item.angle),ImageFormat.NV21,w,h,null)
            check(yuv.compressToJpeg(Rect(0,0,w,h),88,jpeg))
            return Encoded(item.frame,jpeg.toByteArray())
        }

        private fun dispatch(timeout: Boolean) {
            val rear=pending ?: return
            if (rear.token!=link.ticket() || rear.display!=rotation) {
                pending=null
                return
            }
            val front=secondary?.takeIf { link.wantsPair() }
            val other=front?.pending?.takeIf {
                it.token==rear.token && it.display==rear.display &&
                    synchronizedPair(rear.frame.time,it.frame.time)
            }
            if (front!=null && other==null && !timeout) return
            pending=null
            if (other!=null) front.pending=null
            if (!busy.compareAndSet(false,true)) return
            if (lastDisplay!=rear.display) {
                streamId=android.os.SystemClock.elapsedRealtimeNanos()
                lastDisplay=rear.display
            }
            val pair = if (front==null) 0L else streamId
            val time=rear.frame.time
            val g=gravity.closest(time)
            val up=if (link.wantsGravity()) g?.forJpeg(orientation,rear.display,pose)?.let {
                floatArrayOf(it.x,it.y,it.z)
            } else null
            val imu=if (link.wantsImu())
                acceleration.closest(time,orientation,rear.display,pose,g) else null
            encoder.execute {
                try {
                    if (!attached() || rear.token!=link.ticket()) return@execute
                    val main=encode(rear)
                    val second=if (other!=null) runCatching { front.encode(other) }.getOrNull() else null
                    if (attached() && rear.display==rotation) {
                        link.send(rear.token,main.frame,main.jpeg,up,pair,second,imu)
                    }
                } catch (_: Exception) {
                    handler.post { failed("图像编码失败") }
                } finally {
                    busy.set(false)
                }
            }
        }

        fun stop(message: String = "后摄已暂停") {
            if (current !== this) return
            current = null
            torch = false
            hasFlash = false
            status = message
            preview.post { thumbnail(null) }
            secondary?.release()
            release()
        }

        private fun release() {
            pending=null
            runCatching { sensors.unregisterListener(listener) }
            session?.close()
            device?.let {
                closing.closing(it)
                it.close()
            }
            reader?.close()
            surface?.release()
        }
    }
}

private class StreamCalibration(private val option: CameraOption) {
    private val cc = option.cc
    private val size = option.image
    private val active = cc.get(CameraCharacteristics.SENSOR_INFO_ACTIVE_ARRAY_SIZE)
        ?: Rect(0,0,size.width,size.height)
    private val pre = cc.get(CameraCharacteristics.SENSOR_INFO_PRE_CORRECTION_ACTIVE_ARRAY_SIZE) ?: active
    private val physical = cc.get(CameraCharacteristics.SENSOR_INFO_PHYSICAL_SIZE)
    private val pixel = cc.get(CameraCharacteristics.SENSOR_INFO_PIXEL_ARRAY_SIZE)
    private val nominal = cc.get(CameraCharacteristics.LENS_INFO_AVAILABLE_FOCAL_LENGTHS)?.firstOrNull()
    private val fixed = cc.get(CameraCharacteristics.LENS_INTRINSIC_CALIBRATION)

    fun lens(result: CaptureResult?): Lens {
        val w = active.width()
        val h = active.height()
        val crop = result?.get(CaptureResult.SCALER_CROP_REGION)?.takeUnless { it.isEmpty }
            ?: option.digital ?: Rect(0,0,w,h)
        // Logical zoom reports a crop relative to the post-zoom field of view.
        // Use the logical 1x lens as its reference even if the HAL swaps modules.
        val zoom = if (Build.VERSION.SDK_INT >= 30 && option.zoom != 1f)
            result?.get(CaptureResult.CONTROL_ZOOM_RATIO) ?: option.zoom else 1f
        val sensor = if (option.zoom == 1f) result else null
        val metadata = sensor?.get(CaptureResult.LENS_INTRINSIC_CALIBRATION)
        val values = metadata ?: fixed
        val focal = sensor?.get(CaptureResult.LENS_FOCAL_LENGTH) ?: nominal
        fun project(k: Lens) = k.zoom(w,h,zoom).crop(crop.left,crop.top,crop.width(),crop.height(),size.width,size.height)
            .takeIf { it.valid(size.width,size.height) }
        if (values != null && values.size >= 4) {
            val ratio = if (metadata == null && focal != null && nominal != null && nominal > 0)
                focal/nominal else 1f
            project(Lens(values[0]*ratio,values[1]*ratio,values[2]+pre.left-active.left,
                values[3]+pre.top-active.top))?.let { return it }
        }
        if (physical != null && physical.width > 0 && physical.height > 0 && focal != null && focal > 0) {
            project(estimateLens(w,h,physical.width*w/(pixel?.width ?: w),
                physical.height*h/(pixel?.height ?: h),focal))?.let { return it }
        }
        val f = maxOf(size.width,size.height)*.9f*zoom*w/crop.width().coerceAtLeast(1)
        return Lens(f,f,(size.width-1)*.5f,(size.height-1)*.5f)
    }
}
