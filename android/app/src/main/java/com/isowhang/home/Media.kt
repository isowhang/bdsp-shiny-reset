package com.isowhang.home

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack
import android.util.Log
import java.io.BufferedInputStream
import java.io.IOException
import java.io.InputStream
import java.net.HttpURLConnection
import java.net.URL

/**
 * 웹 모니터의 실시간 화면 (/stream.mjpg, multipart JPEG).
 * 따로 스레드에서 읽고 끊기면 몇 초 뒤 다시 붙는다. stop() 으로 끝낸다.
 */
class MjpegStream(private val url: String, private val onFrame: (Bitmap) -> Unit) {
    @Volatile private var running = false
    @Volatile private var conn: HttpURLConnection? = null

    fun start() {
        running = true
        Thread({ loop() }, "mjpeg").start()
    }

    fun stop() {
        running = false
        conn?.disconnect()
    }

    private fun loop() {
        while (running) {
            try {
                val c = URL("$url?t=${System.currentTimeMillis()}").openConnection() as HttpURLConnection
                c.connectTimeout = 5000
                c.readTimeout = 10_000
                conn = c
                if (c.responseCode != 200) throw IOException("HTTP ${c.responseCode}")
                val ins = BufferedInputStream(c.inputStream, 65536)
                while (running) {
                    var len = -1
                    while (true) {
                        val line = readLine(ins) ?: throw IOException("스트림 끝")
                        if (line.isEmpty()) {
                            if (len >= 0) break else continue
                        }
                        if (line.startsWith("Content-Length", ignoreCase = true)) {
                            len = line.substringAfter(":").trim().toIntOrNull() ?: -1
                        }
                    }
                    val data = ByteArray(len)
                    var off = 0
                    while (off < len) {
                        val n = ins.read(data, off, len - off)
                        if (n < 0) throw IOException("스트림 끝")
                        off += n
                    }
                    BitmapFactory.decodeByteArray(data, 0, len)?.let { if (running) onFrame(it) }
                }
            } catch (e: Exception) {
                if (running) Log.d("MjpegStream", "끊김: $e")
            } finally {
                conn?.disconnect()
                conn = null
            }
            if (running) Thread.sleep(3000)
        }
    }

    private fun readLine(ins: InputStream): String? {
        val sb = StringBuilder()
        while (true) {
            val b = ins.read()
            if (b < 0) return if (sb.isEmpty()) null else sb.toString()
            if (b == '\n'.code) return sb.toString().trimEnd('\r')
            if (sb.length < 200) sb.append(b.toChar())
        }
    }
}

/**
 * 게임 소리 (/audio.pcm: 압축 없는 24kHz 스테레오 16비트).
 * 지연이 쌓이지 않게 재생 버퍼가 차 있으면 새 소리를 버린다.
 */
class GameAudio(private val url: String, private val onStatus: (String) -> Unit) {
    @Volatile private var running = false
    @Volatile private var conn: HttpURLConnection? = null
    /** 0.0 ~ 2.0 */
    @Volatile var volume = 1.0f

    val playing get() = running

    fun start() {
        if (running) return
        running = true
        Thread({ loop() }, "game-audio").start()
    }

    fun stop() {
        running = false
        conn?.disconnect()
    }

    private fun loop() {
        val rate = 24000
        val minBuf = AudioTrack.getMinBufferSize(rate, AudioFormat.CHANNEL_OUT_STEREO, AudioFormat.ENCODING_PCM_16BIT)
        val track = AudioTrack.Builder()
            .setAudioAttributes(AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_MEDIA)
                .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC)
                .build())
            .setAudioFormat(AudioFormat.Builder()
                .setSampleRate(rate)
                .setChannelMask(AudioFormat.CHANNEL_OUT_STEREO)
                .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                .build())
            .setBufferSizeInBytes(maxOf(minBuf, rate * 4 / 4))      // 약 0.25초
            .setTransferMode(AudioTrack.MODE_STREAM)
            .setPerformanceMode(AudioTrack.PERFORMANCE_MODE_LOW_LATENCY)
            .build()
        track.play()
        try {
            while (running) {
                try {
                    val c = URL("$url?t=${System.currentTimeMillis()}").openConnection() as HttpURLConnection
                    c.connectTimeout = 5000
                    c.readTimeout = 5000
                    conn = c
                    if (c.responseCode != 200) throw IOException("서버에서 소리를 쓸 수 없어요 (${c.responseCode})")
                    onStatus("")
                    val ins = c.inputStream
                    val buf = ByteArray(4096)
                    var carry = 0
                    while (running) {
                        val n = ins.read(buf, carry, buf.size - carry)
                        if (n < 0) break
                        val total = carry + n
                        val usable = total - total % 4
                        val v = volume
                        if (v != 1.0f) {
                            var i = 0
                            while (i < usable) {
                                val s = (buf[i].toInt() and 0xff) or (buf[i + 1].toInt() shl 8)
                                val x = (s * v).toInt().coerceIn(-32768, 32767)
                                buf[i] = (x and 0xff).toByte()
                                buf[i + 1] = (x shr 8).toByte()
                                i += 2
                            }
                        }
                        if (usable > 0) track.write(buf, 0, usable, AudioTrack.WRITE_NON_BLOCKING)
                        carry = total - usable
                        if (carry > 0) System.arraycopy(buf, usable, buf, 0, carry)
                    }
                } catch (e: Exception) {
                    if (running) onStatus(e.message ?: "소리 연결 끊김")
                } finally {
                    conn?.disconnect()
                    conn = null
                }
                if (running) {
                    onStatus("소리 다시 연결 중...")
                    Thread.sleep(1500)
                }
            }
        } finally {
            track.stop()
            track.release()
        }
    }
}
