package lan.rgs

import android.content.Context
import android.os.Handler
import android.os.Looper
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.AtomicFile
import java.io.File
import java.io.FileNotFoundException
import java.security.KeyStore
import java.util.concurrent.Executors
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey

// One queue for the process, including work submitted by a previous Activity.
internal object HistoryIo {
    private const val PROVIDER = "AndroidKeyStore"
    private const val ALIAS = "lan.rgs.history.v1"
    private val worker = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())

    private fun keyStore() = KeyStore.getInstance(PROVIDER).apply { load(null) }

    private fun secret(create: Boolean): SecretKey {
        val store = keyStore()
        (store.getKey(ALIAS,null) as? SecretKey)?.let { return it }
        check(create)
        val spec = KeyGenParameterSpec.Builder(ALIAS,
            KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setKeySize(256)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setRandomizedEncryptionRequired(true)
            .build()
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES,PROVIDER)
            .apply { init(spec) }.generateKey()
    }

    private class LocalFile(context: Context) : HistoryFile {
        private val file = AtomicFile(File(context.noBackupFilesDir,"computers.v1"))

        override fun read(): ByteArray? = try {
            file.openRead().use { stream ->
                check(stream.channel.size() in 1L..8192L)
                stream.readBytes()
            }
        } catch (e: FileNotFoundException) {
            if (file.baseFile.exists()) throw e
            null
        }

        override fun replace(bytes: ByteArray) {
            val out = file.startWrite()
            try {
                out.write(bytes)
                file.finishWrite(out)
            } catch (e: Exception) {
                file.failWrite(out)
                throw e
            }
            check(bytes.contentEquals(read()))
        }

        override fun clear() {
            file.delete()
            check(read() == null)
            // Also allow recovery from an invalidated key by clearing history.
            runCatching { keyStore().deleteEntry(ALIAS) }
        }
    }

    fun <T> submit(context: Context, task: DeviceHistory.() -> T, done: (Result<T>) -> Unit) {
        val app = context.applicationContext
        worker.execute {
            val result = runCatching { DeviceHistory(LocalFile(app),::secret).task() }
            main.post { done(result) }
        }
    }
}
