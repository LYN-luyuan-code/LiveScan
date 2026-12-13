package lan.rgs

import android.content.Context
import android.graphics.Color
import android.opengl.GLSurfaceView
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.TextView

class LiveStage(
    context: Context,
    private val preview: GLSurfaceView,
    model: ImageView
) : ViewGroup(context) {
    private val gap = (resources.displayMetrics.density * 6).toInt()
    private val empty = TextView(context).apply {
        gravity = Gravity.CENTER
        setTextColor(Color.rgb(178,197,208))
        textSize = 14f
    }
    private val remote = FrameLayout(context).apply {
        setBackgroundColor(Color.rgb(6,12,18))
        addView(model)
        addView(empty)
    }
    private var panels = Panels(0,0,0)
    var mode = DisplayMode.BOTH
        set(value) {
            field = value
            remote.visibility = if (value == DisplayMode.CAMERA) View.GONE else View.VISIBLE
            requestLayout()
        }

    init {
        addView(preview, LayoutParams(-1,-1))
        addView(remote, LayoutParams(-1,-1))
        waiting(false)
    }

    fun waiting(paired: Boolean) {
        empty.text = if (paired) "正在等待电脑回传模型…" else "电脑模型\n连接可信局域网中的电脑后查看"
        empty.visibility = View.VISIBLE
    }

    fun received() { empty.visibility = View.GONE }

    fun addViewModes(controls: View) {
        remote.addView(controls,FrameLayout.LayoutParams(-2,-2,Gravity.TOP or Gravity.END))
    }

    fun addGestureHint(hint: View) {
        remote.addView(hint,FrameLayout.LayoutParams(-2,-2,Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL)
            .apply { bottomMargin = gap })
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val w = MeasureSpec.getSize(widthMeasureSpec)
        val h = MeasureSpec.getSize(heightMeasureSpec)
        panels = Panels.fit(mode,w,h,gap)
        fun exact(size: Int) = MeasureSpec.makeMeasureSpec(size,MeasureSpec.EXACTLY)
        preview.measure(exact(w),exact(panels.cameraHeight))
        if (remote.visibility != View.GONE) remote.measure(exact(w),exact(panels.modelHeight))
        setMeasuredDimension(w,h)
    }

    override fun onLayout(changed: Boolean, l: Int, t: Int, r: Int, b: Int) {
        preview.layout(0,0,r-l,panels.cameraHeight)
        if (remote.visibility != View.GONE) remote.layout(0,panels.modelTop,r-l,b-t)
    }
}
