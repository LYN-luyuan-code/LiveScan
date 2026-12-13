package lan.rgs

// One running job, one replaceable slot. The running job includes UI delivery,
// so a temporarily busy main thread cannot build a queue of decoded bitmaps.
class LatestFrame<T : Any>(private val submit: () -> Unit) {
    private var visible = true
    private var running = false
    private var pending: T? = null

    @Synchronized fun offer(frame: T) {
        pending = frame
        schedule()
    }

    @Synchronized fun visible(value: Boolean) {
        visible = value
        schedule()
    }

    @Synchronized fun take(): T? {
        if (!visible) return null
        return pending.also { pending = null }
    }

    @Synchronized fun clear() { pending = null }

    @Synchronized fun complete() {
        running = false
        schedule()
    }

    private fun schedule() {
        if (visible && !running && pending != null) {
            running = true
            submit()
        }
    }
}
