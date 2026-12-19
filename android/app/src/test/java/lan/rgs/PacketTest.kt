package lan.rgs

import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import org.junit.Assert.*
import org.junit.Test

fun jpeg() = File(System.getProperty("fixture")!!).readBytes()
fun sample(index: Int = 0) = Capture(4_500_000_000L+index*33_333_333L,480,640,Lens(493f,495f,238f,318f))

class PacketTest {
    @Test fun littleEndianPortraitJpegOnly() {
        val frame = sample()
        val image = jpeg()
        val bytes = frame.encode(0x12345678,image)
        val input = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
        assertEquals("RGS3",String(bytes,0,4,Charsets.US_ASCII))
        assertEquals(0x12345678,input.getInt(4))
        assertEquals(frame.time,input.getLong(8))
        assertEquals(480,input.getInt(16))
        assertEquals(640,input.getInt(20))
        assertEquals(493f,input.getFloat(24))
        assertEquals(495f,input.getFloat(28))
        assertEquals(238f,input.getFloat(32))
        assertEquals(318f,input.getFloat(36))
        assertEquals(image.size,input.getInt(40))
        assertEquals(44+image.size,bytes.size)
        assertArrayEquals(image,bytes.copyOfRange(44,bytes.size))
        File(System.getProperty("sampleDir")!!,"sample-v3.rgs3").writeBytes(frame.encode(1,image))
    }

    @Test fun serverFocalBoundsInclusive() {
        val k = Lens(48f,100000f,239.5f,319.5f)
        assertTrue(k.valid(480,640))
        assertFalse(k.copy(fx=47.99f).valid(480,640))
        assertFalse(k.copy(fy=100001f).valid(480,640))
    }

    @Test fun badMetadataIsRejected() {
        val frame = sample()
        val img = jpeg()
        for (bad in listOf(frame.copy(time=0),frame.copy(width=0),frame.copy(height=0),
            frame.copy(lens=frame.lens.copy(fx=Float.NaN)),frame.copy(lens=frame.lens.copy(fy=0f)),
            frame.copy(lens=frame.lens.copy(cx=-1f)),frame.copy(lens=frame.lens.copy(cy=641f)))) {
            assertThrows(IllegalArgumentException::class.java) { bad.encode(1,img) }
        }
        assertThrows(IllegalArgumentException::class.java) { frame.encode(1,byteArrayOf()) }
    }
}
