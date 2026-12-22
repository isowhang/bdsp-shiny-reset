package com.isowhang.home

import kotlinx.coroutines.withContext
import kotlinx.coroutines.Dispatchers
import androidx.compose.ui.viewinterop.AndroidView
import android.widget.ImageView
import android.os.Build
import android.graphics.drawable.Drawable
import android.graphics.drawable.BitmapDrawable
import androidx.compose.ui.graphics.FilterQuality
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Slider
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.net.URLEncoder
import java.text.NumberFormat

private val STATE_COLORS = mapOf(
    "running" to Color(0xFF81C784),
    "paused" to Color(0xFFFFD54F),
    "shiny" to Color(0xFFFFEB3B),
    "check" to Color(0xFFFF9800),
    "connecting" to Color(0xFFFFD54F),
    "pairing" to Color(0xFFFFD54F),
    "reconnecting" to Color(0xFFFFD54F),
    "nocapture" to Color(0xFFFF9800),
    "stopped" to Color(0xFF888888),
)

private val STATE_LONG = mapOf(
    "running" to "실행 중 · 화면 인식 켜짐",
    "paused" to "일시정지 · 게임 화면 그대로 두세요",
    "shiny" to "★ 이로치 의심! 화면을 확인하세요 ★",
    "check" to "화면 인식 실패 · 게임 화면을 확인하세요",
    "connecting" to "스위치에 자동 연결 중...",
    "pairing" to "새 연결 필요 · 스위치에서 '그립/순서 변경' 화면을 열어 주세요",
    "reconnecting" to "연결이 끊겨 다시 연결하는 중...",
    "nocapture" to "캡처보드 화면 없음 · 다시 찾는 중 (버튼은 안 눌러요)",
    "stopped" to "매크로 꺼짐",
)

private val PAD_STATES = mapOf(
    "connected" to ("연결됨" to Color(0xFF81C784)),
    "pairing" to ("연결 대기 (그립/순서 변경 화면 필요)" to Color(0xFFFFD54F)),
    "connecting" to ("연결 중" to Color(0xFFFFD54F)),
    "reconnecting" to ("다시 연결 중" to Color(0xFFFFD54F)),
    "initializing" to ("준비 중" to Color(0xFFFFD54F)),
    "starting" to ("준비 중" to Color(0xFFFFD54F)),
    "crashed" to ("멈춤 · 연결 버튼을 눌러 주세요" to Color(0xFFFF5252)),
    "unreachable" to ("Pi에 연결 안 됨" to Color(0xFFFF5252)),
    "none" to ("Pi 단독 모드" to Color(0xFF888888)),
)

private val GREY = Color(0xFF999999)
private val PANEL = Color(0xFF141414)

private data class Confirm(val text: String, val action: () -> Unit)

@Composable
fun MacroScreen(prefs: Prefs) {
    val base = prefs.serverUrl
    val resumed = isResumed()
    val scope = rememberCoroutineScope()
    var status by remember { mutableStateOf<MacroStatus?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var preview by remember { mutableStateOf<ImageBitmap?>(null) }
    var shot by remember { mutableStateOf<ImageBitmap?>(null) }
    var shotName by remember { mutableStateOf<String?>(null) }
    var confirm by remember { mutableStateOf<Confirm?>(null) }
    var showLog by remember { mutableStateOf(false) }
    var showPad by remember { mutableStateOf(false) }
    var showRecords by remember { mutableStateOf(false) }
    var log by remember { mutableStateOf("") }
    var refreshKey by remember { mutableIntStateOf(0) }
    var padMsg by remember { mutableStateOf("") }
    var saveMsg by remember { mutableStateOf("") }
    var saved by remember { mutableStateOf(false) }
    var records by remember { mutableStateOf<List<ShinyRecord>?>(null) }
    val recordImages = remember { mutableStateMapOf<String, ImageBitmap>() }

    // 게임 소리
    var volume by remember { mutableFloatStateOf(prefs.volume.toFloat()) }
    var soundOn by remember { mutableStateOf(false) }
    var soundMsg by remember { mutableStateOf("") }
    val audio = remember(base) { GameAudio("$base/audio.pcm") { soundMsg = it } }
    DisposableEffect(audio) { onDispose { audio.stop() } }
    audio.volume = volume / 100f

    LaunchedEffect(resumed, base, refreshKey) {
        while (resumed) {
            try {
                status = MacroApi.status(base)
                error = null
            } catch (e: Exception) {
                error = "홈서버에 연결할 수 없어요\n($base, Tailscale 켜져 있나요?)"
            }
            delay(1000)
        }
    }

    // 실시간 화면 (MJPEG 스트림, 화면이 보일 때만)
    val live = status?.previewLive == true
    DisposableEffect(base, resumed, live) {
        if (!(resumed && live)) return@DisposableEffect onDispose { }
        val stream = MjpegStream("$base/stream.mjpg") { preview = it.asImageBitmap() }
        stream.start()
        onDispose { stream.stop() }
    }

    val s = status
    val alert = s?.state == "shiny" || s?.state == "check"
    LaunchedEffect(alert, s?.shot) {
        if (!alert) { saved = false; saveMsg = "" }
        if (alert && s?.shot != null && s.shot != shotName) {
            Http.getBitmap("$base/shot.jpg?n=${URLEncoder.encode(s.shot, "UTF-8")}")?.let {
                shot = it.asImageBitmap()
                shotName = s.shot
            }
        }
    }
    LaunchedEffect(showLog, resumed) {
        while (showLog && resumed) {
            log = runCatching { MacroApi.log(base) }.getOrElse { "(로그를 불러올 수 없어요)" }
            delay(3000)
        }
    }
    suspend fun loadRecords() {
        records = runCatching { MacroApi.records(base) }.getOrNull()
        for (r in records.orEmpty()) {
            val img = r.img ?: continue
            if (img in recordImages) continue
            Http.getBitmap("$base/shiny/img?n=${URLEncoder.encode(img, "UTF-8")}")?.let {
                recordImages[img] = it.asImageBitmap()
            }
        }
    }
    LaunchedEffect(showRecords) { if (showRecords) loadRecords() }

    fun send(path: String) {
        scope.launch {
            try {
                if (path == "/quit" || path == "/kill") prefs.userStoppedAt = System.currentTimeMillis()
                MacroApi.command(base, path)
            } catch (e: Exception) {
                error = "명령 실패: ${e.message}"
            }
            refreshKey++
        }
    }

    suspend fun padPress(button: String): Boolean = try {
        Http.post("$base/pad/press?button=$button", timeoutMs = 5000)
        padMsg = ""
        true
    } catch (e: Exception) {
        padMsg = e.message ?: "입력 실패"
        false
    }

    Column(
        Modifier
            .fillMaxSize()
            .background(if (s?.state == "shiny") Color(0xFF3A2E00) else Color.Black)
            .verticalScroll(rememberScrollState())
            .padding(12.dp),
    ) {
        // 실시간 화면 (스위치 16:9, 3DS 계열은 위+아래 화면 5:6)
        Box(
            Modifier.fillMaxWidth().aspectRatio(if (s == null || s.isSwitch) 16f / 9f else 5f / 6f)
                .clip(RoundedCornerShape(10.dp)).background(Color(0xFF111111)),
            contentAlignment = Alignment.Center,
        ) {
            val p = preview
            if (p != null && live) {
                Image(p, null, Modifier.fillMaxSize(), contentScale = ContentScale.Fit)
            } else {
                Text("캡처 화면 없음 (매크로가 꺼져 있나요?)", color = Color(0xFF777777))
            }
        }

        // 컨트롤러 직접 조작: 화면을 보면서 누를 수 있게 게임 화면 바로 아래 (스위치만)
        if (s?.isSwitch == true) {
            Toggle(if (showPad) "▼ 🎮 컨트롤러 직접 조작 닫기" else "▶ 🎮 컨트롤러 직접 조작") { showPad = !showPad }
            if (showPad) {
                Gamepad(onPress = { padPress(it) })
                if (padMsg.isNotEmpty()) {
                    Text(padMsg, Modifier.fillMaxWidth().padding(top = 8.dp), color = Color(0xFFFFB74D),
                        fontSize = 13.sp, textAlign = TextAlign.Center)
                }
            }
        }

        // 게임 소리
        Row(Modifier.fillMaxWidth().padding(top = 10.dp), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text("게임 소리 ${volume.toInt()}%", color = GREY, fontSize = 14.sp)
                val hint = when {
                    s != null && !s.audioReady -> "서버에 ffmpeg 설치 필요"
                    else -> soundMsg
                }
                if (hint.isNotEmpty()) Text(hint, color = Color(0xFF888888), fontSize = 12.sp)
            }
            Slider(
                value = volume, onValueChange = { volume = it },
                onValueChangeFinished = { prefs.volume = volume.toInt() },
                valueRange = 0f..200f, modifier = Modifier.width(140.dp),
            )
            Spacer(Modifier.width(8.dp))
            Button(
                onClick = {
                    if (audio.playing) { audio.stop(); soundOn = false; soundMsg = "" }
                    else { audio.start(); soundOn = true }
                },
                shape = RoundedCornerShape(10.dp),
                colors = ButtonDefaults.buttonColors(
                    containerColor = if (soundOn) Color(0xFF2A3A55) else Color(0xFF1B1B1B),
                    contentColor = Color.White),
            ) { Text(if (soundOn) "🔊" else "🔇", fontSize = 20.sp) }
        }

        error?.let {
            Spacer(Modifier.height(12.dp))
            Text(it, color = Color(0xFFFF5252), fontSize = 16.sp, fontWeight = FontWeight.Bold)
        }

        if (s != null) {
            Spacer(Modifier.height(12.dp))
            TargetRow(s) { t ->
                confirm = Confirm(
                    "리셋 대상을 ${t.label}(으)로 바꿀까요?\n게임 세이브도 그 포켓몬 앞으로 바꿔야 해요. " +
                        "횟수와 기록은 대상별로 따로 저장돼요."
                ) { send("/target?name=" + URLEncoder.encode(t.name, "UTF-8")) }
            }

            Row(
                Modifier.fillMaxWidth().padding(top = 12.dp),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.Bottom,
            ) {
                Column {
                    Text("리셋 횟수", color = GREY, fontSize = 14.sp)
                    Text(NumberFormat.getInstance().format(s.count),
                        fontSize = 56.sp, fontWeight = FontWeight.ExtraBold, color = Color(0xFFEEEEEE))
                    speedText(s)?.let { Text(it, color = GREY, fontSize = 13.sp) }
                    totalText(s)?.let { Text(it, color = GREY, fontSize = 13.sp) }
                }
                Column(horizontalAlignment = Alignment.End) {
                    // 대상 포켓몬의 이로치 도트 (움직이는 GIF, 픽셀이 뭉개지지 않게 확대)
                    ShinySprite(base, s.dex)
                    Text("누적 확률 %.1f%%".format(s.chance), color = GREY, fontSize = 14.sp)
                }
            }

            Card(Modifier.fillMaxWidth().padding(top = 10.dp)) {
                Text(
                    STATE_LONG[s.state] ?: s.state,
                    Modifier.fillMaxWidth().padding(14.dp),
                    color = STATE_COLORS[s.state] ?: Color.White,
                    fontSize = 19.sp, fontWeight = FontWeight.Bold, textAlign = TextAlign.Center,
                )
            }

            s.detect?.let { d ->
                val c1 = s.colorNames.getOrElse(0) { "색1" }
                val c2 = s.colorNames.getOrElse(1) { "색2" }
                val line2 = if (d.optString("delta2").isNotEmpty())
                    "\n등장 ${d.optString("delta").ifEmpty { "-" }}초 · 다음 대사 ${d.optString("delta2")}초 · " +
                        "$c1 ${d.optString("blue")} · $c2 ${d.optString("teal")}" else ""
                Text(
                    "마지막 판별 (${d.optString("count")}번째): ${d.optString("result")}$line2",
                    Modifier.padding(top = 10.dp), color = Color(0xFFAAAAAA), fontSize = 14.sp,
                )
            }

            // 시작(재개) / 정지 / 프로그램 종료 (웹과 같은 규칙)
            Row(Modifier.fillMaxWidth().padding(top = 14.dp), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                val big = Modifier.weight(1f).height(60.dp)
                BigButton(if (s.paused) "▶ 재개" else "▶ 매크로 시작", Color(0xFF2E7D32), big,
                    enabled = s.state == "stopped" || s.paused) {
                    confirm = when {
                        s.paused -> Confirm("다시 리셋을 시작할까요?\n이로치를 이미 잡았는지 꼭 확인하세요!") { send("/resume") }
                        !s.ready -> Confirm("${s.label}은(는) 아직 준비 전이에요.\n녹화로 기준값을 먼저 잡아야 해요.") {}
                        else -> Confirm("매크로를 시작할까요?\n게임이 ${s.label} 앞에서 저장된 상태인지 확인하세요.") { send("/start") }
                    }
                }
                BigButton("■ 정지", Color(0xFFC62828), big, enabled = s.state in setOf("running", "reconnecting")) {
                    send("/pause")
                }
            }
            BigButton("✕ 프로그램 종료", Color(0xFF555555),
                Modifier.fillMaxWidth().padding(top = 10.dp).height(52.dp), enabled = s.state != "stopped") {
                confirm = Confirm("매크로 프로그램을 종료할까요?\n(다시 쓰려면 '매크로 시작')") { send("/quit") }
            }

            // 이로치로 멈췄을 때: 화면 + 기록 저장
            val sh = shot
            if (alert && sh != null) {
                Text("멈췄을 때 화면", Modifier.padding(top = 16.dp), color = GREY, fontSize = 14.sp)
                Image(sh, null, Modifier.fillMaxWidth().padding(top = 6.dp).clip(RoundedCornerShape(10.dp)),
                    contentScale = ContentScale.FillWidth)
            }
            val clip = s.clip
            if (alert && clip != null) {
                val uri = LocalUriHandler.current
                BigButton("▶ 멈추기 직전 장면 영상 보기", Color(0xFF1565C0),
                    Modifier.fillMaxWidth().padding(top = 10.dp).height(52.dp)) {
                    uri.openUri("$base/clip.mp4?n=${URLEncoder.encode(clip, "UTF-8")}")
                }
            }
            if (alert) {
                BigButton("✨ 이로치로 기록 저장", Color(0xFF2E7D32),
                    Modifier.fillMaxWidth().padding(top = 10.dp).height(52.dp), enabled = !saved) {
                    scope.launch {
                        try {
                            val r = Http.post("$base/shiny/save")
                            saveMsg = r.optString("msg")
                            if (r.optBoolean("ok")) { saved = true; if (showRecords) loadRecords() }
                        } catch (e: Exception) {
                            saveMsg = "저장 실패: ${e.message}"
                        }
                    }
                }
                if (saveMsg.isNotEmpty()) Text(saveMsg, Modifier.padding(top = 6.dp), color = GREY, fontSize = 14.sp)
            }

            // 컨트롤러 (스위치만)
            if (s.isSwitch) {
                val (padText, padColor) = PAD_STATES[s.pad] ?: (s.pad to Color(0xFFEEEEEE))
                Row(
                    Modifier.fillMaxWidth().padding(top = 14.dp).clip(RoundedCornerShape(10.dp))
                        .background(PANEL).padding(horizontal = 12.dp, vertical = 10.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween,
                ) {
                    Column(Modifier.weight(1f)) {
                        Text("🎮 컨트롤러", color = GREY, fontSize = 14.sp)
                        Text(padText, color = padColor, fontWeight = FontWeight.Bold)
                    }
                    Button(onClick = {
                        val connected = s.pad == "connected"
                        confirm = Confirm(
                            if (connected) "이미 연결돼 있어요. 새로 페어링할까요?\n(스위치에서 '그립/순서 변경' 화면을 열어야 해요)"
                            else "컨트롤러를 연결할까요?\n예전 스위치에 자동으로 붙어 보고, 안 되면 새로 페어링해요.\n" +
                                "(새 페어링은 스위치에서 '그립/순서 변경' 화면이 필요해요)"
                        ) {
                            scope.launch {
                                padMsg = "연결 요청 중..."
                                padMsg = try {
                                    Http.post("$base/pad/connect?mode=" + if (connected) "pair" else "reconnect",
                                        timeoutMs = 90_000)
                                    "요청했어요. 스위치에서 '그립/순서 변경' 화면을 열어 두세요."
                                } catch (e: Exception) {
                                    e.message ?: "연결 요청 실패"
                                }
                                refreshKey++
                            }
                        }
                    }, colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF2A3A55),
                        contentColor = Color.White)) { Text("컨트롤러 연결") }
                }
                if (!showPad && padMsg.isNotEmpty()) {
                    Text(padMsg, color = Color(0xFFFFB74D), fontSize = 13.sp)
                }
            }
        }

        // 이로치 기록
        Toggle(if (showRecords) "▼ ✨ 이로치 기록 닫기" else "▶ ✨ 이로치 기록") { showRecords = !showRecords }
        if (showRecords) {
            val recs = records
            when {
                recs == null -> Text("불러오는 중...", color = GREY)
                recs.isEmpty() -> Text("아직 저장한 이로치가 없어요", color = GREY)
                else -> recs.forEach { r ->
                    Row(Modifier.fillMaxWidth().padding(vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                        r.img?.let { recordImages[it] }?.let {
                            Image(it, null, Modifier.width(128.dp).clip(RoundedCornerShape(6.dp)),
                                contentScale = ContentScale.FillWidth)
                            Spacer(Modifier.width(10.dp))
                        }
                        Column {
                            Text("${r.label} · ${NumberFormat.getInstance().format(r.count)}번째 리셋",
                                color = Color(0xFFEEEEEE), fontWeight = FontWeight.Bold)
                            Text(r.time, color = GREY, fontSize = 13.sp)
                        }
                    }
                }
            }
        }

        // 로그 / 고급
        Toggle(if (showLog) "▼ 로그 / 고급 닫기" else "▶ 로그 보기 / 고급") { showLog = !showLog }
        if (showLog) {
            Text(
                log.ifEmpty { "불러오는 중..." },
                Modifier.fillMaxWidth().heightIn(max = 320.dp).background(Color(0xFF111111))
                    .verticalScroll(rememberScrollState(Int.MAX_VALUE)).padding(10.dp),
                color = Color(0xFFAAAAAA), fontSize = 11.sp, fontFamily = FontFamily.Monospace,
            )
            Row(Modifier.fillMaxWidth().padding(top = 10.dp), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                BigButton("블루투스 재시작", Color(0xFF555555), Modifier.weight(1f).height(48.dp)) {
                    confirm = Confirm("블루투스를 재시작할까요?") { send("/bt-restart") }
                }
                BigButton("강제 종료", Color(0xFFC62828), Modifier.weight(1f).height(48.dp)) {
                    confirm = Confirm("매크로를 강제로 끌까요?\n(종료 버튼이 안 먹힐 때만 쓰세요)") { send("/kill") }
                }
            }
        }
    }

    confirm?.let { c ->
        AlertDialog(
            onDismissRequest = { confirm = null },
            text = { Text(c.text) },
            confirmButton = { TextButton(onClick = { confirm = null; c.action() }) { Text("확인") } },
            dismissButton = { TextButton(onClick = { confirm = null }) { Text("취소") } },
        )
    }
}

private fun totalText(s: MacroStatus): String? {
    val t = s.total ?: return null
    val sec = t.optLong("sec")
    val d = sec / 86400
    val h = sec % 86400 / 3600
    val m = sec % 3600 / 60
    val est = if (t.optBoolean("estimated")) "약 " else ""
    return "총 소요 시간 $est" + (if (d > 0) "${d}일 " else "") + (if (d > 0 || h > 0) "${h}시간 " else "") + "${m}분"
}

private fun speedText(s: MacroStatus): String? {
    val sp = s.speed ?: return null
    val lastHour = sp.optInt("last_hour")
    if (sp.isNull("per_hour")) return "최근 1시간 ${lastHour}회"
    val perHour = sp.optDouble("per_hour")
    val avg = sp.optInt("avg_sec")
    return "시간당 약 ${Math.round(perHour)}회 · 1회 ${avg / 60}분 ${avg % 60}초 · 최근 1시간 ${lastHour}회"
}

@Composable
private fun Toggle(text: String, onClick: () -> Unit) {
    TextButton(onClick = onClick, modifier = Modifier.padding(top = 8.dp)) {
        Text(text, color = Color(0xFFAAAAAA))
    }
}

@Composable
private fun TargetRow(s: MacroStatus, onPick: (Target) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween) {
        Column(Modifier.weight(1f)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("리셋 대상 ", color = GREY, fontSize = 14.sp)
                Text(s.label, color = Color(0xFFEEEEEE), fontSize = 18.sp, fontWeight = FontWeight.Bold)
                Text(" · ${s.platformLabel}", color = GREY, fontSize = 14.sp)
            }
            if (s.state != "stopped") Text("(매크로를 종료하면 바꿀 수 있어요)", color = Color(0xFF777777), fontSize = 12.sp)
        }
        Box {
            OutlinedButton(onClick = { open = true }, enabled = s.state == "stopped") { Text("바꾸기") }
            DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
                for (t in s.targets) {
                    DropdownMenuItem(
                        text = { Text("[${t.platformLabel}] ${t.label}" + if (t.ready) "" else " (준비 전)") },
                        onClick = { open = false; if (t.name != s.target) onPick(t) },
                    )
                }
            }
        }
    }
}

/** 스위치 컨트롤러 직접 조작 패널. 십자키는 누르고 있으면 반복 */
@Composable
private fun Gamepad(onPress: suspend (String) -> Boolean) {
    Column(Modifier.fillMaxWidth().padding(top = 6.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            for ((l, b) in listOf("ZL" to "ZL", "L" to "L", "R" to "R", "ZR" to "ZR")) {
                PadKey(l, b, onPress, Modifier.width(72.dp).height(44.dp))
            }
        }
        Row(Modifier.padding(top = 12.dp), horizontalArrangement = Arrangement.spacedBy(28.dp)) {
            Cross(
                up = { PadKey("▲", "DPAD_UP", onPress, KEY, repeat = true) },
                left = { PadKey("◀", "DPAD_LEFT", onPress, KEY, repeat = true) },
                right = { PadKey("▶", "DPAD_RIGHT", onPress, KEY, repeat = true) },
                down = { PadKey("▼", "DPAD_DOWN", onPress, KEY, repeat = true) },
            )
            Cross(
                up = { PadKey("X", "X", onPress, KEY, CircleShape) },
                left = { PadKey("Y", "Y", onPress, KEY, CircleShape) },
                right = { PadKey("A", "A", onPress, KEY, CircleShape) },
                down = { PadKey("B", "B", onPress, KEY, CircleShape) },
            )
        }
        Row(Modifier.padding(top = 12.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            for ((l, b) in listOf("−" to "MINUS", "●" to "CAPTURE", "⌂" to "HOME", "＋" to "PLUS")) {
                PadKey(l, b, onPress, Modifier.width(72.dp).height(44.dp))
            }
        }
    }
}

private val KEY = Modifier.size(56.dp)

@Composable
private fun Cross(
    up: @Composable () -> Unit, left: @Composable () -> Unit,
    right: @Composable () -> Unit, down: @Composable () -> Unit,
) {
    Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(6.dp)) {
        up()
        Row(horizontalArrangement = Arrangement.spacedBy(62.dp)) { left(); right() }
        down()
    }
}

@Composable
private fun PadKey(
    label: String, button: String, onPress: suspend (String) -> Boolean, modifier: Modifier,
    shape: Shape = RoundedCornerShape(12.dp), repeat: Boolean = false,
) {
    val scope = rememberCoroutineScope()
    var held by remember { mutableStateOf(false) }
    Box(
        modifier.clip(shape).background(if (held) Color(0xFF2A3A55) else Color(0xFF262626))
            .pointerInput(button) {
                detectTapGestures(onPress = {
                    held = true
                    val job = scope.launch {
                        val ok = onPress(button)
                        if (ok && repeat) {
                            delay(250)
                            while (true) {
                                onPress(button)
                                delay(180)
                            }
                        }
                    }
                    tryAwaitRelease()
                    held = false
                    job.cancel()
                })
            },
        contentAlignment = Alignment.Center,
    ) {
        Text(label, color = Color(0xFFEEEEEE), fontSize = 18.sp, fontWeight = FontWeight.ExtraBold)
    }
}

@Composable
fun BigButton(text: String, color: Color, modifier: Modifier, enabled: Boolean = true, onClick: () -> Unit) {
    Button(onClick = onClick, modifier = modifier, enabled = enabled, shape = RoundedCornerShape(12.dp),
        colors = ButtonDefaults.buttonColors(containerColor = color, contentColor = Color.White,
            disabledContainerColor = color.copy(alpha = 0.3f), disabledContentColor = Color.White.copy(alpha = 0.5f))) {
        Text(text, fontSize = 18.sp, fontWeight = FontWeight.Bold)
    }
}


/** 대상 포켓몬의 이로치 도트 (정지 그림. 움직이는 GIF 는 웹에서만) */
@Composable
private fun ShinySprite(base: String, dex: Int?) {
    var drawable by remember { mutableStateOf<Drawable?>(null) }
    LaunchedEffect(base, dex) {
        drawable = null
        if (dex == null) return@LaunchedEffect
        // 앱을 켠 직후엔 Tailscale 이 아직 안 붙어 있거나 서버가 처음 받아 오는 중이라 실패할 수 있음
        // → 한 번 실패하고 끝내지 않고 받아질 때까지 다시 시도 (정지 PNG, 안 되면 GIF 첫 장면)
        var wait = 3_000L
        while (drawable == null) {
            val bytes = Http.getBytes("$base/sprite/$dex.png") ?: Http.getBytes("$base/sprite/$dex.gif")
            if (bytes != null) {
                drawable = withContext(Dispatchers.Default) {
                    android.graphics.BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
                        ?.let { BitmapDrawable(null, it) }
                }
            }
            if (drawable == null) {
                delay(wait)
                wait = (wait * 2).coerceAtMost(60_000L)
            }
        }
    }
    val d = drawable ?: return
    AndroidView(
        factory = { ctx -> ImageView(ctx).apply { scaleType = ImageView.ScaleType.FIT_CENTER } },
        update = { v ->
            d.isFilterBitmap = false                 // 도트가 흐려지지 않게
            v.setImageDrawable(d)
        },
        modifier = Modifier.size(104.dp),
    )
}
