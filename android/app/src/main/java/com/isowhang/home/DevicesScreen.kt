package com.isowhang.home

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay
import org.json.JSONObject

private val CARD = Color(0xFF141414)
private val SUB = Color(0xFF888888)
private val TXT = Color(0xFFCCCCCC)

private fun tempColor(c: Double?) = when {
    c == null -> Color(0xFFEEEEEE)
    c >= 80 -> Color(0xFFFF5252)
    c >= 65 -> Color(0xFFFF9800)
    else -> Color(0xFF81C784)
}

private fun pctColor(p: Double?) = when {
    p == null -> TXT
    p >= 90 -> Color(0xFFFF5252)
    p >= 75 -> Color(0xFFFF9800)
    else -> TXT
}

private fun JSONObject.dbl(k: String): Double? = if (has(k) && !isNull(k)) optDouble(k) else null
private fun gb(b: Long) = "%.1fGB".format(b / 1073741824.0)
private fun uptime(s: Long): String {
    val d = s / 86400; val h = s % 86400 / 3600; val m = s % 3600 / 60
    return (if (d > 0) "${d}일 " else "") + (if (h > 0) "${h}시간 " else "") + "${m}분"
}

/** 🌡️ 기기: 방 온도·습도(가습기 센서) + 홈서버·라즈베리파이 온도, CPU, 메모리, 디스크 (웹 /system) */
@Composable
fun DevicesScreen(prefs: Prefs) {
    val base = prefs.serverUrl
    val resumed = isResumed()
    var data by remember { mutableStateOf<JSONObject?>(null) }
    var error by remember { mutableStateOf<String?>(null) }

    LaunchedEffect(resumed, base) {
        while (resumed) {
            try {
                data = Http.getJson("$base/system", 8000)
                error = null
            } catch (e: Exception) {
                error = "홈서버에 연결할 수 없어요 ($base)"
            }
            delay(3000)
        }
    }

    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        error?.let { Text(it, color = Color(0xFFFF5252)) }
        val d = data ?: run {
            if (error == null) Text("불러오는 중...", color = SUB)
            return@Column
        }

        val room = d.optJSONObject("room")
        Card {
            Header("🏠 방 (가습기 센서)", room?.let { if (it.optBoolean("power")) "가습기 켜짐" else "가습기 꺼짐" } ?: "")
            if (room == null) {
                Text("가습기 센서 값을 못 읽었어요", color = SUB)
            } else {
                Row(Modifier.fillMaxWidth().padding(top = 10.dp), horizontalArrangement = Arrangement.SpaceAround) {
                    Big(room.dbl("temperature")?.let { "%.1f°".format(it) } ?: "-", "온도")
                    Big(room.dbl("humidity")?.let { "${it.toInt()}%" } ?: "-",
                        "습도 (목표 ${room.optInt("target_humidity")}%)")
                }
            }
        }

        val devs = d.optJSONArray("devices")
        for (i in 0 until (devs?.length() ?: 0)) DeviceCard(devs!!.getJSONObject(i))
    }
}

@Composable
private fun DeviceCard(o: JSONObject) {
    var showTemps by remember { mutableStateOf(false) }
    Card {
        Header(o.optString("name"), o.optString("host"))
        Text(o.optString("role"), color = SUB, fontSize = 13.sp)
        if (!o.optBoolean("ok")) {
            Text(o.optString("error", "응답 없음"), Modifier.padding(top = 8.dp), color = Color(0xFFFF5252))
            return@Card
        }
        val cpuT = o.dbl("cpu_temp")
        val cpuP = o.dbl("cpu_percent")
        Row(Modifier.fillMaxWidth().padding(vertical = 10.dp), horizontalArrangement = Arrangement.SpaceAround) {
            Big(cpuT?.let { "%.0f°".format(it) } ?: "-", "CPU 온도", tempColor(cpuT))
            Big(cpuP?.let { "${Math.round(it)}%" } ?: "-", "CPU 사용", pctColor(cpuP))
        }
        o.optJSONObject("memory")?.let {
            Meter("메모리", it.optDouble("percent"),
                "${gb(it.optLong("used"))} / ${gb(it.optLong("total"))} (${Math.round(it.optDouble("percent"))}%)")
        }
        o.optJSONObject("disk")?.let {
            Meter("디스크", it.optDouble("percent"),
                "${gb(it.optLong("used"))} / ${gb(it.optLong("total"))} (${Math.round(it.optDouble("percent"))}%)")
        }
        o.optJSONArray("load")?.let { l ->
            Line("부하 (1·5·15분, 코어 ${o.optInt("cpus")})", List(l.length()) { l.optDouble(it) }.joinToString(" · "))
        }
        Line("켜진 지", uptime(o.optLong("uptime")))
        o.optJSONObject("battery")?.let { Line("배터리", "${it.optInt("percent")}% · ${it.optString("status")}") }
        o.optJSONObject("throttled")?.let { t ->
            val now = t.optJSONArray("now")
            val list = List(now?.length() ?: 0) { now!!.getString(it) }
            val past = t.optBoolean("past")
            Line("전원·발열 제한",
                if (list.isNotEmpty()) list.joinToString(", ") else if (past) "지금은 정상 (예전에 문제 있었음)" else "정상",
                if (list.isNotEmpty()) Color(0xFFFF5252) else if (past) Color(0xFFFF9800) else Color(0xFF81C784))
        }
        val temps = o.optJSONArray("temps")
        if (temps != null && temps.length() > 1) {
            TextButton(onClick = { showTemps = !showTemps }) {
                Text((if (showTemps) "▼" else "▶") + " 센서별 온도 ${temps.length()}개", color = Color(0xFFAAAAAA), fontSize = 13.sp)
            }
            if (showTemps) for (i in 0 until temps.length()) {
                val t = temps.getJSONObject(i)
                val c = t.optDouble("c")
                Line(t.optString("label"), "%.1f°".format(c), tempColor(c))
            }
        }
    }
}

@Composable
private fun Card(content: @Composable () -> Unit) {
    Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(CARD).padding(14.dp)) { content() }
}

@Composable
private fun Header(title: String, right: String) {
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.Bottom) {
        Text(title, color = Color(0xFFEEEEEE), fontSize = 19.sp, fontWeight = FontWeight.Bold)
        Text(right, color = SUB, fontSize = 13.sp)
    }
}

@Composable
private fun Big(value: String, label: String, color: Color = Color(0xFFEEEEEE)) {
    Column(horizontalAlignment = Alignment.CenterHorizontally) {
        Text(value, color = color, fontSize = 32.sp, fontWeight = FontWeight.Bold)
        Text(label, color = Color(0xFF999999), fontSize = 13.sp)
    }
}

@Composable
private fun Line(label: String, value: String, color: Color = TXT) {
    Row(Modifier.fillMaxWidth().padding(vertical = 2.dp), horizontalArrangement = Arrangement.SpaceBetween) {
        Text(label, color = TXT, fontSize = 14.sp)
        Text(value, color = color, fontSize = 14.sp)
    }
}

@Composable
private fun Meter(label: String, pct: Double, text: String) {
    Line(label, text, pctColor(pct))
    Box(Modifier.fillMaxWidth().padding(top = 3.dp, bottom = 8.dp).height(8.dp).clip(RoundedCornerShape(4.dp))
        .background(Color(0xFF2A2A2A))) {
        Box(Modifier.fillMaxHeight().fillMaxWidth((pct / 100).toFloat().coerceIn(0f, 1f)).background(Color(0xFF6AA0FF)))
    }
}
