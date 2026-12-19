package lan.rgs

enum class DisplayMode(val label: String) {
    BOTH("双画面"), CAMERA("相机"), MODEL("模型")
}

data class Panels(val cameraHeight: Int, val modelTop: Int, val modelHeight: Int) {
    companion object {
        fun fit(mode: DisplayMode, width: Int, height: Int, gap: Int): Panels {
            // Model-only mode covers a live camera surface. Never detach or hide the preview.
            if (mode == DisplayMode.MODEL) return Panels(height, 0, height)
            if (mode == DisplayMode.CAMERA) return Panels(height, height, 0)
            val spacing = gap.coerceIn(0, (height - 2).coerceAtLeast(0))
            val model = minOf((width * 2 + 1) / 3, (height - spacing) / 2)
            return Panels(height - model - spacing, height - model, model)
        }
    }
}
