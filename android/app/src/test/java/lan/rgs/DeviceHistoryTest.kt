package lan.rgs

import java.io.IOException
import java.security.GeneralSecurityException
import java.util.UUID
import javax.crypto.KeyGenerator
import org.junit.Assert.*
import org.junit.Test

internal class MemoryHistoryFile : HistoryFile {
    var bytes: ByteArray? = null
    var failWrite = false
    var writes = 0
    override fun read() = bytes?.copyOf()
    override fun replace(bytes: ByteArray) {
        if (failWrite) throw IOException()
        writes++
        this.bytes = bytes.copyOf()
    }
    override fun clear() { bytes = null }
}

class DeviceHistoryTest {
    private val file = MemoryHistoryFile()
    private fun newKey() = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()
    private var secret = newKey()
    private fun open() = DeviceHistory(file) { secret }
    private fun code() = UUID.randomUUID().toString().replace("-","")
    private val a = "192.168.1.3:8765"
    private val b = "192.168.1.3:8766"

    @Test fun normalizedDeviceAndPortOrderSurviveRestart() {
        val one = code()
        val two = code()
        val updated = code()
        val history = open()
        assertTrue(history.list().isEmpty())
        history.remember(a,one)
        history.rename(a,"书房电脑")
        history.remember(b,two)
        assertEquals(b,open().list().first().target)
        history.remember("192.168.001.003:08765",updated)
        val restarted = open()
        assertEquals(listOf(Computer(a,"书房电脑"),Computer(b)),restarted.list())
        assertTrue(restarted.code(a) == updated)
        assertTrue(restarted.code(b) == two)
        assertFalse(restarted.list().toString().contains(updated))
        val data = file.bytes!!.toString(Charsets.ISO_8859_1)
        for (c in listOf(one,two,updated)) assertFalse(data.contains(c))
        val previous = file.bytes!!
        history.remember(a,updated)
        assertFalse(previous.contentEquals(file.bytes!!))
        assertEquals(2,open().list().size)
    }

    @Test fun tenMostRecentOnlyAndNoReorderOnSelection() {
        val devices = (1..12).map { "10.0.0.$it:8765" }
        devices.forEach { open().remember(it,code()) }
        assertEquals(devices.takeLast(10).reversed(),open().list().map { it.target })
        val count = file.writes
        open().code(devices[2])
        assertEquals(count,file.writes)
        assertEquals(devices.last(),open().list().first().target)
        open().remember(devices[2],code())
        assertEquals(devices[2],open().list().first().target)
        assertEquals(10,open().list().size)
    }

    @Test fun singleDeleteAndClearAreDurable() {
        open().remember(a,code())
        open().remember(b,code())
        open().remove(b)
        assertEquals(listOf(Computer(a)),open().list())
        assertThrows(NoSuchElementException::class.java) { open().code(b) }
        open().clear()
        assertNull(file.bytes)
        assertTrue(open().list().isEmpty())
    }

    @Test fun tamperingAddressCiphertextAndKeyCannotRecoverCode() {
        open().remember(a,code())
        val original = file.bytes!!.copyOf()
        val addressOffset = original.toString(Charsets.ISO_8859_1).indexOf(a)
        assertTrue(addressOffset >= 0)
        b.toByteArray().copyInto(file.bytes!!,addressOffset)
        assertThrows(GeneralSecurityException::class.java) { open().code(b) }
        file.bytes = original.copyOf().apply { this[lastIndex] = (last().toInt() xor 1).toByte() }
        assertThrows(GeneralSecurityException::class.java) { open().code(a) }
        file.bytes = original
        secret = newKey()
        assertThrows(GeneralSecurityException::class.java) { open().code(a) }
        val replacement = code()
        open().remember(a,replacement)
        assertTrue(open().code(a) == replacement)
    }

    @Test fun failuresDoNotOverwriteLastGoodRecordOrStorePlaintext() {
        val original = code()
        open().remember(a,original)
        val old = file.bytes!!.copyOf()
        file.failWrite = true
        assertThrows(IOException::class.java) { open().remember(b,code()) }
        assertTrue(old.contentEquals(file.bytes!!))
        assertTrue(open().code(a) == original)
        val unavailable = DeviceHistory(file) { throw GeneralSecurityException() }
        assertThrows(GeneralSecurityException::class.java) { unavailable.remember(a,code()) }
        assertTrue(old.contentEquals(file.bytes!!))
        file.bytes = old.copyOf(3)
        assertThrows(IllegalStateException::class.java) { open().list() }
        open().clear()
        assertTrue(open().list().isEmpty())
    }

    @Test fun savedReferenceIsInvalidAfterEditsAndLateResultCannotSwitchDevices() {
        val form = HistoryForm()
        form.select(a)
        val snapshot = form.revision
        assertTrue(form.mayUse(a,snapshot))
        assertFalse(form.mayUse(b,snapshot))
        form.edit()
        assertFalse(form.mayUse(a,snapshot))
        assertNull(form.selection)
        form.select(b)
        assertFalse(form.mayUse(a,snapshot))
        val pending = form.revision
        form.select(a)
        form.select(b)
        assertFalse(form.mayUse(b,pending))
        form.forget(a)
        assertEquals(b,form.selection)
        form.forget(b)
        assertNull(form.selection)
        form.select(a)
        form.forget(null)
        assertNull(form.selection)
    }

    @Test fun deletingClearsOnlyTheSelectedFormAndNeverManualInput() {
        val form = HistoryForm()
        form.select(a)
        assertFalse(form.forget(b))
        assertTrue(form.forget(a))
        assertNull(form.selection)
        form.select(b)
        assertTrue(form.forget(null))
        form.select(a)
        // A typed code or endpoint edit unbinds the form. The UI clears
        // input fields only when forget() returns true.
        form.edit()
        assertFalse(form.forget(a))
        assertFalse(form.forget(null))
        assertFalse(form.mayUse(a,form.revision))
    }
}
