package lan.rgs

import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.DataInputStream
import java.io.DataOutputStream
import javax.crypto.Cipher
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

internal data class Computer(val target: String, val alias: String = "") {
    val host get() = target.substringBefore(':')
    val port get() = target.substringAfter(':')
    val title get() = alias.ifEmpty { target }
}

// The field never receives a decrypted saved value. Edits invalidate the
// reference, not the text of a new code entered manually.
internal class HistoryForm {
    var selection: String? = null
        private set
    var revision = 0L
        private set

    fun select(target: String) {
        revision++
        selection = target
    }

    fun edit() {
        revision++
        selection = null
    }

    fun forget(target: String?): Boolean {
        if (selection == null || target != null && selection != target) return false
        edit()
        return true
    }

    fun invalidatePending() { revision++ }

    fun mayUse(target: String, snapshot: Long) =
        snapshot == revision && target == selection
}

internal interface HistoryFile {
    fun read(): ByteArray?
    fun replace(bytes: ByteArray)
    fun clear()
}

// This class is used only on the serial history executor. Metadata is local,
// and each encrypted code is authenticated against its canonical IP and port.
internal class DeviceHistory(private val file: HistoryFile, private val key: (Boolean) -> SecretKey) {
    private class Record(val device: Computer, val sealed: ByteArray)

    private fun canonical(target: String): String {
        val port = target.substringAfter(':',"").toIntOrNull() ?: 0
        return requireNotNull(lanAddress(target.substringBefore(':'),port))
    }

    private fun context(target: String) = "lan.rgs/history/1/$target".toByteArray()

    private fun encrypt(target: String, code: String): ByteArray {
        require(code.matches(Regex("[a-zA-Z0-9]{8,128}")))
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE,key(true))
        val iv = cipher.iv
        check(iv.size == 12)
        cipher.updateAAD(context(target))
        val raw = code.toByteArray()
        return try { iv + cipher.doFinal(raw) } finally { raw.fill(0) }
    }

    fun code(target: String): String {
        val address = canonical(target)
        val sealed = read().first { it.device.target == address }.sealed
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE,key(false),GCMParameterSpec(128,sealed,0,12))
        cipher.updateAAD(context(address))
        val raw = cipher.doFinal(sealed,12,sealed.size-12)
        return try {
            val value = raw.toString(Charsets.UTF_8)
            check(value.matches(Regex("[a-zA-Z0-9]{8,128}")))
            value
        } finally { raw.fill(0) }
    }

    private fun read(): List<Record> {
        val bytes = file.read() ?: return emptyList()
        check(bytes.size in 5..8192)
        return DataInputStream(ByteArrayInputStream(bytes)).use { input ->
            check(input.readInt() == 0x52474801)
            val count = input.readUnsignedByte()
            check(count <= 10)
            val seen = mutableSetOf<String>()
            val entries = List(count) {
                val target = input.readUTF()
                check(canonical(target) == target && seen.add(target))
                val alias = input.readUTF()
                check(alias.length <= 24 && alias.none { it.isISOControl() })
                val n = input.readUnsignedShort()
                check(n in 36..156)
                Record(Computer(target,alias),ByteArray(n).also { input.readFully(it) })
            }
            check(input.available() == 0)
            entries
        }
    }

    private fun write(records: List<Record>) {
        if (records.isEmpty()) return file.clear()
        val bytes = ByteArrayOutputStream()
        DataOutputStream(bytes).use { out ->
            out.writeInt(0x52474801)
            out.writeByte(records.size)
            for (r in records) {
                out.writeUTF(r.device.target)
                out.writeUTF(r.device.alias)
                out.writeShort(r.sealed.size)
                out.write(r.sealed)
            }
        }
        file.replace(bytes.toByteArray())
    }

    fun list() = read().map { it.device }

    fun remember(target: String, code: String) {
        val address = canonical(target)
        val records = read()
        val device = records.find { it.device.target == address }?.device ?: Computer(address)
        val first = Record(device,encrypt(address,code))
        write(listOf(first) + records.filterNot { it.device.target == address }.take(9))
    }

    fun rename(target: String, name: String) {
        val alias = name.trim()
        require(alias.length <= 24 && alias.none { it.isISOControl() })
        val records = read()
        check(records.any { it.device.target == target })
        write(records.map {
            if (it.device.target == target) Record(it.device.copy(alias=alias),it.sealed) else it
        })
    }

    fun remove(target: String) = write(read().filterNot { it.device.target == target })
    fun clear() = file.clear()
}
