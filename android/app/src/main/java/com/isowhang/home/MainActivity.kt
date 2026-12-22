package com.isowhang.home

import android.Manifest
import android.annotation.SuppressLint
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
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
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Slider
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.currentStateAsState
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.net.URLEncoder
import java.text.NumberFormat

class MainActivity : ComponentActivity() {
    private val askNotify = registerForActivityResult(ActivityResultContracts.RequestPermission()) {}

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        AlertService.createChannels(this)
        if (Build.VERSION.SDK_INT >= 33) askNotify.launch(Manifest.permission.POST_NOTIFICATIONS)
        val prefs = Prefs(this)
        if (prefs.alertsEnabled && prefs.ntfyTopic.isNotEmpty()) AlertService.start(this)

        setContent {
            MaterialTheme(colorScheme = darkColorScheme()) {
                App(prefs)
            }
        }
    }
}

const val POKEDEX_URL = "https://pokedex-tracker-zeta.vercel.app"

/** 화면이 켜져 있을 때만 주기적으로 새로고침하기 위한 값 */
@Composable
fun isResumed(): Boolean {
    val state by LocalLifecycleOwner.current.lifecycle.currentStateAsState()
    return state.isAtLeast(Lifecycle.State.RESUMED)
}

@Composable
private fun App(prefs: Prefs) {
    var tab by rememberSaveable { mutableIntStateOf(0) }
    Scaffold(
        containerColor = Color.Black,
        bottomBar = {
            NavigationBar {
                val ctx = LocalContext.current
                listOf("✨" to "이로치", "🌡️" to "기기", "📘" to "도감", "⚙️" to "설정").forEachIndexed { i, (icon, label) ->
                    NavigationBarItem(
                        selected = tab == i,
                        onClick = {
                            if (i == 2) ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(POKEDEX_URL)))
                            else tab = i
                        },
                        icon = { Text(icon, fontSize = 20.sp) },
                        label = { Text(label) },
                    )
                }
            }
        },
    ) { pad ->
        Box(Modifier.padding(pad).fillMaxSize()) {
            when (tab) {
                0 -> MacroScreen(prefs)
                1 -> DevicesScreen(prefs)
                else -> SettingsScreen(prefs)
            }
        }
    }
}

@Composable
private fun Metric(label: String, value: String, color: Color = Color(0xFFEEEEEE)) {
    Column(horizontalAlignment = Alignment.CenterHorizontally) {
        Text(value, fontSize = 30.sp, fontWeight = FontWeight.Bold, color = color)
        Text(label, fontSize = 13.sp, color = Color(0xFF999999))
    }
}

@Composable
fun SettingRow(label: String, control: @Composable () -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween) {
        Text(label, color = Color(0xFFEEEEEE), fontSize = 16.sp)
        control()
    }
}

// =================================================================== 설정
@SuppressLint("BatteryLife")
@Composable
private fun SettingsScreen(prefs: Prefs) {
    val ctx = LocalContext.current
    var server by remember { mutableStateOf(prefs.serverUrl) }
    var topic by remember { mutableStateOf(prefs.ntfyTopic) }
    var alerts by remember { mutableStateOf(prefs.alertsEnabled) }
    var watch by remember { mutableStateOf(prefs.watchServer) }
    var saved by remember { mutableStateOf(false) }

    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("설정", fontSize = 22.sp, fontWeight = FontWeight.Bold, color = Color(0xFFEEEEEE))
        OutlinedTextField(server, { server = it; saved = false }, Modifier.fillMaxWidth(),
            label = { Text("이로치 매크로 서버") }, singleLine = true,
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri))
        OutlinedTextField(topic, { topic = it; saved = false }, Modifier.fillMaxWidth(),
            label = { Text("ntfy 알림 주제 (서버의 bdsp_ntfy_topic.txt 값)") }, singleLine = true)

        SettingRow("푸시 알림 받기") { Switch(checked = alerts, onCheckedChange = { alerts = it; saved = false }) }
        SettingRow("서버·매크로 꺼짐 감시") { Switch(checked = watch, onCheckedChange = { watch = it; saved = false }) }

        Button(onClick = {
            val topicChanged = topic.trim() != prefs.ntfyTopic
            prefs.serverUrl = server
            prefs.ntfyTopic = topic
            prefs.alertsEnabled = alerts
            prefs.watchServer = watch
            if (topicChanged) prefs.lastNtfyId = null
            if (alerts && prefs.ntfyTopic.isNotEmpty()) {
                AlertService.start(ctx)
                if (topicChanged) AlertService.reconnect(ctx)
            } else {
                AlertService.stop(ctx)
            }
            saved = true
        }, Modifier.fillMaxWidth()) { Text(if (saved) "저장됨 ✓" else "저장") }

        HorizontalDivider()
        Text("알림이 늦거나 안 오면", fontWeight = FontWeight.Bold, color = Color(0xFFEEEEEE))
        Text(
            "휴대폰이 배터리 절약으로 앱을 멈추지 않게 예외로 등록해 주세요. " +
                "상단의 \"알림 대기 중\" 알림은 길게 눌러 숨겨도 돼요.",
            color = Color(0xFFAAAAAA), fontSize = 14.sp,
        )
        val pm = ctx.getSystemService(PowerManager::class.java)
        OutlinedButton(onClick = {
            if (!pm.isIgnoringBatteryOptimizations(ctx.packageName)) {
                ctx.startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
                    Uri.parse("package:${ctx.packageName}")))
            } else {
                ctx.startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
            }
        }, Modifier.fillMaxWidth()) { Text("배터리 최적화 예외 등록") }
        OutlinedButton(onClick = {
            AlertService.show(ctx, "★ 테스트 알림 ★", "이로치 알림은 이렇게 와요.", AlertService.CH_SHINY)
        }, Modifier.fillMaxWidth()) { Text("알림 테스트") }
        OutlinedButton(onClick = {
            ctx.startActivity(Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                .putExtra(Settings.EXTRA_APP_PACKAGE, ctx.packageName))
        }, Modifier.fillMaxWidth()) { Text("알림 종류별 소리·진동 설정") }

        Spacer(Modifier.height(8.dp))
        Text(
            "홈서버는 Tailscale 안에서만 열려 있어요. 밖에서 쓸 때는 휴대폰 Tailscale 을 켜 두세요. " +
                "푸시 알림(ntfy)은 Tailscale 없이도 와요.",
            color = Color(0xFF777777), fontSize = 13.sp,
        )
    }
}
