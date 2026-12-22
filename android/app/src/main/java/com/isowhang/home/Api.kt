package com.isowhang.home

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

/** 앱 설정 (서버 주소, 알림 주제) */
class Prefs(context: Context) {
    private val sp = context.getSharedPreferences("home", Context.MODE_PRIVATE)

    var serverUrl: String
        get() = sp.getString("server", DEFAULT_SERVER)!!
        set(v) = sp.edit().putString("server", v.trim().trimEnd('/')).apply()

    var humidifierUrl: String
        get() = sp.getString("humidifier", DEFAULT_HUMIDIFIER)!!
        set(v) = sp.edit().putString("humidifier", v.trim().trimEnd('/')).apply()

    /** ntfy 주제 이름. 비밀번호 역할이라 앱 안에만 저장 */
    var ntfyTopic: String
        get() = sp.getString("topic", "")!!
        set(v) = sp.edit().putString("topic", v.trim()).apply()

    var alertsEnabled: Boolean
        get() = sp.getBoolean("alerts", true)
        set(v) = sp.edit().putBoolean("alerts", v).apply()

    /** 매크로가 예고 없이 꺼지거나 서버가 안 보일 때도 알림 */
    var watchServer: Boolean
        get() = sp.getBoolean("watch", true)
        set(v) = sp.edit().putBoolean("watch", v).apply()

    /** 마지막으로 받은 ntfy 메시지 id (끊겼다 다시 붙을 때 놓친 알림을 받기 위해) */
    var lastNtfyId: String?
        get() = sp.getString("ntfy_last", null)
        set(v) = sp.edit().putString("ntfy_last", v).apply()

    /** 앱에서 직접 종료를 누른 시각 (그때는 "매크로 꺼짐" 알림을 보내지 않음) */
    /** 게임 소리 음량 0~200 (%) */
    var volume: Int
        get() = sp.getInt("volume", 100)
        set(v) = sp.edit().putInt("volume", v).apply()

    var userStoppedAt: Long
        get() = sp.getLong("user_stop", 0)
        set(v) = sp.edit().putLong("user_stop", v).apply()

    companion object {
        const val DEFAULT_SERVER = "http://homeserver:8080"
        const val DEFAULT_HUMIDIFIER = "http://homeserver:8081"
    }
}

class ApiException(msg: String) : IOException(msg)

object Http {
    private fun open(url: String, method: String, timeoutMs: Int): HttpURLConnection {
        val c = URL(url).openConnection() as HttpURLConnection
        c.requestMethod = method
        c.connectTimeout = timeoutMs
        c.readTimeout = timeoutMs
        c.useCaches = false
        return c
    }

    suspend fun getJson(url: String, timeoutMs: Int = 5000): JSONObject = withContext(Dispatchers.IO) {
        val c = open(url, "GET", timeoutMs)
        try {
            val text = (if (c.responseCode < 400) c.inputStream else c.errorStream)
                ?.bufferedReader()?.readText() ?: ""
            val obj = runCatching { JSONObject(text) }.getOrNull()
            if (c.responseCode >= 400) throw ApiException(obj?.optString("error") ?: "HTTP ${c.responseCode}")
            obj ?: throw ApiException("응답을 읽을 수 없어요")
        } finally {
            c.disconnect()
        }
    }

    suspend fun post(url: String, body: JSONObject? = null, timeoutMs: Int = 15000): JSONObject =
        withContext(Dispatchers.IO) {
            val c = open(url, "POST", timeoutMs)
            try {
                c.doOutput = true
                c.setRequestProperty("Content-Type", "application/json; charset=utf-8")
                c.outputStream.use { it.write((body?.toString() ?: "").toByteArray()) }
                val text = (if (c.responseCode < 400) c.inputStream else c.errorStream)
                    ?.bufferedReader()?.readText() ?: ""
                val obj = runCatching { JSONObject(text) }.getOrNull() ?: JSONObject()
                if (c.responseCode >= 400) throw ApiException(obj.optString("error", "HTTP ${c.responseCode}"))
                obj
            } finally {
                c.disconnect()
            }
        }

    suspend fun getBytes(url: String, timeoutMs: Int = 8000): ByteArray? = withContext(Dispatchers.IO) {
        try {
            val c = open(url, "GET", timeoutMs)
            try {
                if (c.responseCode != 200) null else c.inputStream.use { it.readBytes() }
            } finally {
                c.disconnect()
            }
        } catch (e: IOException) {
            null
        }
    }

    suspend fun getBitmap(url: String, timeoutMs: Int = 5000): Bitmap? = withContext(Dispatchers.IO) {
        try {
            val c = open(url, "GET", timeoutMs)
            try {
                if (c.responseCode != 200) null
                else c.inputStream.use { BitmapFactory.decodeStream(it) }
            } finally {
                c.disconnect()
            }
        } catch (e: IOException) {
            null
        }
    }
}

/** 웹 모니터(web_monitor.py)의 리셋 대상 */
data class Target(val name: String, val label: String, val ready: Boolean, val platformLabel: String)

/** 웹 모니터(web_monitor.py)의 /status 응답 */
data class MacroStatus(
    val target: String,
    val label: String,
    val platform: String,          // switch / 3ds / ds / gba
    val platformLabel: String,
    val colorNames: List<String>,
    val targets: List<Target>,
    val count: Int,
    val state: String,
    val chance: Double,
    val speed: JSONObject?,        // per_hour, avg_sec, last_hour
    val total: JSONObject?,        // sec, estimated (이 대상 매크로 총 소요 시간)
    val detect: JSONObject?,
    val previewLive: Boolean,
    val audioReady: Boolean,
    val pad: String,               // Pi 컨트롤러 상태
    val shot: String?,
    val clip: String?,             // 멈추기 직전 장면 영상 (.mp4)
    val dex: Int?,                 // 대상 포켓몬 도감 번호 (이로치 도트 /sprite/<dex>.png)
) {
    val ready get() = targets.any { it.name == target && it.ready }
    val paused get() = state in setOf("paused", "shiny", "check")
    val isSwitch get() = platform == "switch"

    companion object {
        fun parse(o: JSONObject): MacroStatus {
            val names = o.optJSONArray("color_names")
            val ts = o.optJSONArray("targets")
            return MacroStatus(
                target = o.optString("target"),
                label = o.optString("label"),
                platform = o.optString("platform", "switch"),
                platformLabel = o.optString("platform_label", "스위치"),
                colorNames = List(names?.length() ?: 0) { names!!.getString(it) },
                targets = List(ts?.length() ?: 0) {
                    val t = ts!!.getJSONObject(it)
                    Target(t.getString("name"), t.getString("label"), t.optBoolean("ready"),
                        t.optString("platform_label", "스위치"))
                },
                count = o.optInt("count"),
                state = o.optString("state", "stopped"),
                chance = o.optDouble("chance", 0.0),
                speed = o.optJSONObject("speed"),
                total = o.optJSONObject("total"),
                detect = o.optJSONObject("detect"),
                previewLive = o.optBoolean("preview_live"),
                audioReady = o.optBoolean("audio_ready"),
                pad = o.optString("pad", "none"),
                shot = o.optString("shot").takeIf { it.isNotEmpty() && it != "null" },
                clip = o.optString("clip").takeIf { it.isNotEmpty() && it != "null" },
                dex = o.optInt("dex", 0).takeIf { it > 0 },
            )
        }
    }
}

/** 저장한 이로치 기록 (/shiny/records) */
data class ShinyRecord(val label: String, val count: Int, val time: String, val img: String?)

object MacroApi {
    suspend fun status(base: String) = MacroStatus.parse(Http.getJson("$base/status"))
    suspend fun command(base: String, path: String) = Http.post("$base$path")
    suspend fun log(base: String): String = withContext(Dispatchers.IO) {
        val c = URL("$base/log").openConnection() as HttpURLConnection
        c.connectTimeout = 5000; c.readTimeout = 10000
        try { c.inputStream.bufferedReader().readText() } finally { c.disconnect() }
    }
    suspend fun records(base: String): List<ShinyRecord> = withContext(Dispatchers.IO) {
        val c = URL("$base/shiny/records").openConnection() as HttpURLConnection
        c.connectTimeout = 5000; c.readTimeout = 10000
        try {
            val a = org.json.JSONArray(c.inputStream.bufferedReader().readText())
            List(a.length()) {
                val r = a.getJSONObject(it)
                ShinyRecord(r.optString("label"), r.optInt("count"), r.optString("time"),
                    r.optString("img").takeIf { s -> s.isNotEmpty() && s != "null" })
            }.reversed()
        } finally { c.disconnect() }
    }
}

/** 가습기 API(humidifier_api.py) 응답 */
data class HumidifierStatus(
    val power: Boolean,
    val mode: String,          // manual / auto / sleep
    val targetHumidity: Int,
    val humidity: Int?,
    val temperature: Double?,
    val waterLevel: Int?,      // 0 부족, 1 보통, 2 가득
    val status: String,        // off / working / drying / cleaning
    val fault: Int,
    val led: Int,
    val buzzer: Boolean,
    val childLock: Boolean,
    val dry: Boolean,
) {
    companion object {
        fun parse(o: JSONObject) = HumidifierStatus(
            power = o.optBoolean("power"),
            mode = o.optString("mode", "auto"),
            targetHumidity = o.optInt("target_humidity", 50),
            humidity = if (o.has("humidity")) o.optInt("humidity") else null,
            temperature = if (o.has("temperature")) o.optDouble("temperature") else null,
            waterLevel = if (o.has("water_level")) o.optInt("water_level") else null,
            status = o.optString("status", ""),
            fault = o.optInt("fault", 0),
            led = o.optInt("led", 2),
            buzzer = o.optBoolean("buzzer"),
            childLock = o.optBoolean("child_lock"),
            dry = o.optBoolean("dry"),
        )
    }
}

object HumidifierApi {
    suspend fun status(base: String) = HumidifierStatus.parse(Http.getJson("$base/humidifier", 8000))
    suspend fun set(base: String, vararg kv: Pair<String, Any>): HumidifierStatus {
        val body = JSONObject()
        for ((k, v) in kv) body.put(k, v)
        return HumidifierStatus.parse(Http.post("$base/humidifier", body))
    }
}
