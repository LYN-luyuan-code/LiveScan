package lan.rgs

import android.graphics.ImageFormat
import android.graphics.Rect
import android.graphics.YuvImage
import android.media.Image
import android.opengl.GLES11Ext.GL_TEXTURE_EXTERNAL_OES
import android.opengl.GLES20.*
import android.opengl.GLSurfaceView
import com.google.ar.core.*
import com.google.ar.core.exceptions.CameraNotAvailableException
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.FloatBuffer
import java.security.SecureRandom
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import javax.microedition.khronos.egl.EGLConfig
import javax.microedition.khronos.opengles.GL10
import kotlin.math.abs

class CameraRenderer(private val link: Link) : GLSurfaceView.Renderer {
    @Volatile var session: Session? = null
    @Volatile var rotation = 0
    @Volatile var tracking = "等待相机"
    @Volatile var depthInfo = "深度待检测"
    @Volatile var capability = ""
    var automatic = false
    var raw = false
    private var texture = 0
    private var program = 0
    private var width = 0
    private var height = 0
    private var lastRotation = -1
    private var previousSession: Session? = null
    private val xy = floats().put(floatArrayOf(-1f,-1f, 1f,-1f, -1f,1f, 1f,1f)).apply { rewind() }
    private val uv = floats()
    private val worker = Executors.newSingleThreadExecutor()
    private val jpeg = ByteArrayOutputStream(65536)
    private val encoding = AtomicBoolean()
    private val gate = CaptureGate()
    private val cloudData = CloudSnapshot()
    private val uPlane = ChromaPlane()
    private val vPlane = ChromaPlane()
    private val cpu = FloatArray(10)
    private val cpuSamples = FloatArray(10)
    private val textureSamples = FloatArray(10)
    private var depthIssue = ""
    private var registrationForFrame: Registration? = null
    private var measuredWidth = 0
    private var measuredHeight = 0
    private var depthFrames = 0
    private var rgbFrames = 0
    private var anchor: Anchor? = null
    private var anchorId = 0L
    private var mapGeneration = -1L
    private val random = SecureRandom()
    @Volatile var calibration = ""
    private var nv21 = ByteArray(0)

    fun close() = worker.shutdown()
    private fun floats(): FloatBuffer = ByteBuffer.allocateDirect(32).order(ByteOrder.nativeOrder()).asFloatBuffer()
    private fun shader(kind: Int, source: String): Int = glCreateShader(kind).also {
        glShaderSource(it,source)
        glCompileShader(it)
        val ok = IntArray(1)
        glGetShaderiv(it,GL_COMPILE_STATUS,ok,0)
        check(ok[0] != 0) { glGetShaderInfoLog(it) }
    }

    override fun onSurfaceCreated(gl: GL10?, config: EGLConfig?) {
        previousSession = null
        val ids = IntArray(1)
        glGenTextures(1,ids,0)
        texture = ids[0]
        glBindTexture(GL_TEXTURE_EXTERNAL_OES,texture)
        glTexParameteri(GL_TEXTURE_EXTERNAL_OES,GL_TEXTURE_MIN_FILTER,GL_LINEAR)
        glTexParameteri(GL_TEXTURE_EXTERNAL_OES,GL_TEXTURE_MAG_FILTER,GL_LINEAR)
        glTexParameteri(GL_TEXTURE_EXTERNAL_OES,GL_TEXTURE_WRAP_S,GL_CLAMP_TO_EDGE)
        glTexParameteri(GL_TEXTURE_EXTERNAL_OES,GL_TEXTURE_WRAP_T,GL_CLAMP_TO_EDGE)
        program = glCreateProgram()
        glAttachShader(program, shader(GL_VERTEX_SHADER,
            "attribute vec2 p,t; varying vec2 v; void main(){v=t;gl_Position=vec4(p,0.,1.);}"))
        glAttachShader(program, shader(GL_FRAGMENT_SHADER,
            "#extension GL_OES_EGL_image_external : require\nprecision mediump float; varying vec2 v; uniform samplerExternalOES camera; void main(){gl_FragColor=texture2D(camera,v);}"))
        glBindAttribLocation(program,0,"p")
        glBindAttribLocation(program,1,"t")
        glLinkProgram(program)
        glDisable(GL_DEPTH_TEST)
    }

    override fun onSurfaceChanged(gl: GL10?, w: Int, h: Int) {
        width = w
        height = h
        lastRotation = -1
        glViewport(0,0,w,h)
    }

    override fun onDrawFrame(gl: GL10?) {
        glClear(GL_COLOR_BUFFER_BIT)
        val ar = session ?: return
        try {
            val changed = previousSession !== ar || lastRotation != rotation
            if (changed) {
                lastRotation = rotation
                ar.setDisplayGeometry(lastRotation,width,height)
                ar.setCameraTextureName(texture)
                previousSession = ar
            }
            val frame = ar.update()
            if (changed || frame.hasDisplayGeometryChanged()) {
                xy.rewind()
                uv.rewind()
                frame.transformCoordinates2d(Coordinates2d.OPENGL_NORMALIZED_DEVICE_COORDINATES,
                    xy,Coordinates2d.TEXTURE_NORMALIZED,uv)
            }
            if (frame.timestamp == 0L) return
            glUseProgram(program)
            glActiveTexture(GL_TEXTURE0)
            glBindTexture(GL_TEXTURE_EXTERNAL_OES,texture)
            glEnableVertexAttribArray(0)
            glEnableVertexAttribArray(1)
            xy.rewind()
            uv.rewind()
            glVertexAttribPointer(0,2,GL_FLOAT,false,0,xy)
            glVertexAttribPointer(1,2,GL_FLOAT,false,0,uv)
            glDrawArrays(GL_TRIANGLE_STRIP,0,4)
            val camera = frame.camera
            val generation = link.mapGeneration()
            if (generation != mapGeneration) {
                anchor?.detach()
                anchor = null
                mapGeneration = generation
                gate.reset()
                depthFrames = 0
                rgbFrames = 0
                calibration = ""
                depthInfo = "等待采集"
            }
            val ok = camera.trackingState == TrackingState.TRACKING
            tracking = if (ok) "追踪正常" else "暂停上传 · ${camera.trackingFailureReason}"
            if (!ok) return
            if (anchor?.trackingState == TrackingState.STOPPED) {
                tracking = "锚点已失效 · 请重置"
                return
            }
            if (anchor?.trackingState == TrackingState.PAUSED) {
                tracking = "等待锚点恢复 · 暂停上传"
                return
            }
            if (encoding.get() || !gate.probe(frame.timestamp)) return
            val token = link.ticket() ?: return
            if (generation != link.mapGeneration()) return
            capture(ar,frame,camera,token,link.frameVersion() == 2)
        } catch (_: com.google.ar.core.exceptions.NotYetAvailableException) {
            depthInfo = "彩色帧未就绪"
        } catch (_: CameraNotAvailableException) {
            tracking = "相机被占用，请返回桌面后重试"
            session = null
        } catch (e: Exception) {
            tracking = "等待相机 · ${e.javaClass.simpleName}"
        }
    }

    // Called only on the GL thread between two Session.update() calls.
    private fun world(ar: Session, frame: Frame, camera: Camera): World? {
        val fixed = anchor ?: ar.createAnchor(Pose.makeTranslation(camera.pose.translation)).also {
            anchor = it
            do { anchorId = random.nextLong() } while (anchorId == 0L)
        }
        if (fixed.trackingState != TrackingState.TRACKING) {
            tracking = "等待锚点追踪"
            return null
        }
        val pose = fixed.pose
        val result = World(anchorId,pose.translation,pose.rotationQuaternion)
        cloudData.clear()
        try {
            frame.acquirePointCloud().use { cloud ->
                cloudData.snapshot(frame.timestamp,cloud.timestamp,cloud.ids,cloud.points)
            }
        } catch (_: Exception) {
            cloudData.clear()
        }
        return result
    }

    private fun capture(ar: Session, frame: Frame, camera: Camera, token: Long, extended: Boolean) {
        val ci = camera.imageIntrinsics
        val f = ci.focalLength
        val c = ci.principalPoint
        val size = ci.imageDimensions
        val w = size[0]
        val h = size[1]
        if (w !in 2..4096 || h !in 2..4096 || w%2 != 0 || h%2 != 0 || w*h > 4194304 ||
            !f.all { it.isFinite() && it > 1f } || !c.all { it.isFinite() }) {
            depthInfo = "相机内参或尺寸异常"
            return
        }
        val k = Lens(f[0],f[1],c[0],c[1])
        val time = frame.timestamp
        // Avoid holding the camera Image while acquiring depth or confidence.
        // Never re-use an old plane or change the sensor timestamp.
        registrationForFrame = null
        val dense = if (automatic) readDepth(frame,k,w,h,false) else null
        val smoothIssue = depthIssue
        val sparse = if (raw && (extended || dense == null)) readDepth(frame,k,w,h,true) else null
        val measured = dense ?: sparse
        if (!gate.allow(time,measured != null)) return
        if (measured == null) {
            val issue = when {
                automatic && raw -> "平滑 $smoothIssue · Raw $depthIssue"
                automatic -> smoothIssue
                raw -> depthIssue
                else -> "设备不支持"
            }
            depthInfo = "仅 RGB · $issue"
        }
        val pose = camera.pose
        val pixels = w*h
        val rgbTime = frame.acquireCameraImage().use { rgb ->
            if (rgb.timestamp <= 0 || abs(rgb.timestamp-time) > 10_000_000 ||
                w != rgb.width || h != rgb.height || rgb.format != ImageFormat.YUV_420_888) {
                depthInfo = "彩色帧不同步或尺寸异常"
                return
            }
            if (nv21.size != pixels*3/2) nv21 = ByteArray(pixels*3/2)
            val planes = rgb.planes
            planes[0].let { copyPlane(it.buffer,it.rowStride,it.pixelStride,w,h,nv21,0,1) }
            planes[1].let { uPlane.snapshot(it.buffer,it.rowStride,it.pixelStride,w/2,h/2) }
            planes[2].let { vPlane.snapshot(it.buffer,it.rowStride,it.pixelStride,w/2,h/2) }
            rgb.timestamp
        }
        val world = if (extended) world(ar,frame,camera) ?: return else null
        val data = Capture(time,rgbTime,w,h,k,pose.translation,pose.rotationQuaternion,measured,world)
        gate.accepted(time,measured?.time)
        if (measured != null) depthFrames++ else rgbFrames++
        calibration = "f ${k.fx.toInt()}×${k.fy.toInt()} px  深度 $depthFrames/${depthFrames+rgbFrames}" +
            if (measured == null) "" else "  ΔZ ${abs(measured.time-time)/1_000_000} ms"
        encoding.set(true)
        worker.execute {
            try {
                if (link.ticket() != token) return@execute
                val d = if (extended) hybrid(sparse,dense) else measured
                if (d != null) depthInfo = when {
                    d.mixed -> "混合深度"
                    d.confidence != null -> "Raw + 置信度"
                    else -> "平滑深度"
                }
                vPlane.interleave(nv21,pixels)
                uPlane.interleave(nv21,pixels+1)
                val ready = data.copy(depth=d,anchor=world?.let(cloudData::attach))
                jpeg.reset()
                val image = YuvImage(nv21,ImageFormat.NV21,w,h,null)
                if (image.compressToJpeg(Rect(0,0,w,h),82,jpeg))
                    link.send(token,ready,jpeg.toByteArray())
            } catch (_: Exception) {
                depthInfo = "编码失败，已丢帧"
            } finally {
                encoding.set(false)
            }
        }
    }

    private fun registration(frame: Frame, k: Lens, w: Int, h: Int, dw: Int, dh: Int): Registration? {
        try {
            cpu.fill(Float.NaN)
            frame.transformCoordinates2d(Coordinates2d.TEXTURE_NORMALIZED,
                Registration.probes,Coordinates2d.IMAGE_PIXELS,cpu)
            Registration.fromCpu(dw,dh,k,cpu)?.let { return it }
        } catch (_: Exception) {
            // Try the independently measured inverse below.
        }
        for (i in cpuSamples.indices)
            cpuSamples[i] = Registration.probes[i]*(if (i%2 == 0) w else h)
        textureSamples.fill(Float.NaN)
        frame.transformCoordinates2d(Coordinates2d.IMAGE_PIXELS,cpuSamples,
            Coordinates2d.TEXTURE_NORMALIZED,textureSamples)
        return Registration.fromImage(dw,dh,k,w,h,textureSamples)
    }

    private fun readDepth(frame: Frame, k: Lens, w: Int, h: Int, useRaw: Boolean): Depth? {
        fun reject(reason: String): Depth? {
            depthIssue = reason
            return null
        }
        return try {
            val image = if (useRaw) frame.acquireRawDepthImage16Bits() else frame.acquireDepthImage16Bits()
            image.use { d ->
                gate.issue(frame.timestamp,d.timestamp)?.let { return reject(it) }
                val reg = registrationForFrame?.takeIf { d.width == measuredWidth && d.height == measuredHeight }
                    ?: registration(frame,k,w,h,d.width,d.height)?.also {
                        registrationForFrame = it
                        measuredWidth = d.width
                        measuredHeight = d.height
                    } ?: return reject("配准失败")
                fun pack(img: Image, size: Int) = img.planes[0].let {
                    reg.pack(it.buffer,it.rowStride,it.pixelStride,size)
                }
                val conf = if (useRaw) frame.acquireRawDepthConfidenceImage().use {
                    if (it.timestamp != d.timestamp || it.width != d.width || it.height != d.height)
                        return reject("置信度不同步")
                    pack(it,1)
                } else null
                if (conf != null && conf.all { it == 0.toByte() }) return reject("置信度全零")
                val mm = pack(d,2)
                if (mm.all { it == 0.toByte() }) return reject("深度全零")
                Depth(d.timestamp,reg.width,reg.height,reg.lens,mm,conf)
            }
        } catch (_: com.google.ar.core.exceptions.NotYetAvailableException) {
            reject("待就绪，请横移")
        } catch (_: com.google.ar.core.exceptions.ResourceExhaustedException) {
            reject("图像资源忙")
        } catch (_: com.google.ar.core.exceptions.NotTrackingException) {
            reject("追踪中断")
        } catch (e: Exception) {
            reject(e.javaClass.simpleName.take(26))
        }
    }
}
