package com.isowhang.home

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.graphics.Bitmap
import android.os.Build
import android.os.IBinder
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.runInterruptible
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder

/**
 * 푸시 알림을 받는 상주 서비스.
 *
 * 1) 매크로(bdsp_reset.py)가 ntfy.sh 로 보내는 알림(이로치, 화면 확인, 오류 ...)을
 *    ntfy 의 JSON 스트림으로 계속 받아서 휴대폰 알림으로 띄운다. (Tailscale 꺼져 있어도 됨)
 * 2) 1분마다 홈서버 상태를 확인해서, 매크로가 알림 없이 꺼지거나 서버가 안 보이면 알려 준다.
 */
class AlertService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    @Volatile private var conn: HttpURLConnection? = null
    private lateinit var prefs: Prefs

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        prefs = Prefs(this)
        createChannels(this)
        val n = NotificationCompat.Builder(this, CH_SERVICE)
            .setSmallIcon(R.drawable.ic_stat)
            .setContentTitle("알림 대기 중")
            .setContentText("이로치·매크로 알림을 받고 있어요")
            .setOngoing(true)
            .setContentIntent(openAppIntent(this))
            .build()
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(ID_SERVICE, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
        } else {
            startForeground(ID_SERVICE, n)
        }
        scope.launch { ntfyLoop() }
        scope.launch { watchLoop() }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_RECONNECT) conn?.disconnect()   // 주제가 바뀌면 다시 접속
        return START_STICKY
    }

    override fun onDestroy() {
        scope.cancel()
        conn?.disconnect()
        super.onDestroy()
    }

    // ------------------------------------------------------------ ntfy 스트림
    private suspend fun ntfyLoop() {
        var backoff = 5_000L
        while (scope.isActive) {
            val topic = prefs.ntfyTopic
            if (topic.isEmpty()) {
                delay(30_000)
                continue
            }
            try {
                val since = prefs.lastNtfyId?.let { "?since=" + URLEncoder.encode(it, "UTF-8") } ?: ""
                val c = URL("https://ntfy.sh/${URLEncoder.encode(topic, "UTF-8")}/json$since")
                    .openConnection() as HttpURLConnection
                c.connectTimeout = 15_000
                c.readTimeout = 120_000          // ntfy 는 45초마다 keepalive 를 보냄
                conn = c
                runInterruptible {
                    c.inputStream.bufferedReader().useLines { lines ->
                        for (line in lines) {
                            backoff = 5_000L
                            handleNtfy(line)
                        }
                    }
                }
            } catch (e: Exception) {
                Log.w(TAG, "ntfy 연결 끊김: $e")
            } finally {
                conn?.disconnect()
                conn = null
            }
            delay(backoff)
            backoff = (backoff * 2).coerceAtMost(60_000L)
        }
    }

    private fun handleNtfy(line: String) {
        val o = runCatching { JSONObject(line) }.getOrNull() ?: return
        if (o.optString("event") != "message") return
        val id = o.optString("id")
        if (id.isNotEmpty()) {
            if (id == prefs.lastNtfyId) return
            prefs.lastNtfyId = id
        }
        // 12시간보다 오래된 밀린 알림은 무시 (휴대폰이 오래 꺼져 있었던 경우)
        val age = System.currentTimeMillis() / 1000 - o.optLong("time")
        if (age > 12 * 3600) return
        if (!prefs.alertsEnabled) return

        val priority = o.optInt("priority", 3)
        val image = o.optJSONObject("attachment")?.optString("url")?.takeIf { it.isNotEmpty() }
            ?.let { url -> runCatching { downloadBitmap(url) }.getOrNull() }
        show(
            this,
            title = o.optString("title", "알림"),
            text = o.optString("message"),
            channel = when {
                priority >= 5 -> CH_SHINY
                priority >= 4 -> CH_ALERT
                else -> CH_INFO
            },
            image = image,
        )
    }

    private fun downloadBitmap(url: String): Bitmap? {
        val c = URL(url).openConnection() as HttpURLConnection
        c.connectTimeout = 10_000; c.readTimeout = 20_000
        return try {
            c.inputStream.use { android.graphics.BitmapFactory.decodeStream(it) }
        } finally {
            c.disconnect()
        }
    }

    // ------------------------------------------------------------ 서버 상태 감시
    private suspend fun watchLoop() {
        var lastState: String? = null
        var downSince = 0L
        var downWarned = false
        while (scope.isActive) {
            if (prefs.watchServer && prefs.alertsEnabled) {
                try {
                    val s = MacroApi.status(prefs.serverUrl)
                    val now = System.currentTimeMillis()
                    val wasRunning = lastState in RUNNING
                    val userStopped = now - prefs.userStoppedAt < 5 * 60_000
                    if (wasRunning && s.state == "stopped" && !userStopped) {
                        show(this, "매크로가 꺼졌어요",
                            "${s.label} ${s.count}회에서 매크로 서비스가 멈췄어요. 로그를 확인하세요.", CH_ALERT)
                    }
                    if (downWarned) {
                        show(this, "홈서버 다시 연결됨", "매크로 상태: ${stateText(s.state)}", CH_INFO)
                    }
                    lastState = s.state
                    downSince = 0L
                    downWarned = false
                } catch (e: Exception) {
                    val now = System.currentTimeMillis()
                    if (downSince == 0L) downSince = now
                    // 직전까지 매크로가 돌고 있었는데 5분 넘게 서버가 안 보이면 한 번 알림
                    if (!downWarned && lastState in RUNNING && now - downSince > 5 * 60_000) {
                        show(this, "홈서버에 연결할 수 없어요",
                            "5분째 응답이 없어요. 서버 전원이나 Tailscale 연결을 확인하세요.", CH_ALERT)
                        downWarned = true
                    }
                }
            }
            delay(60_000)
        }
    }

    companion object {
        private const val TAG = "AlertService"
        const val ACTION_RECONNECT = "reconnect"
        const val CH_SERVICE = "service"
        const val CH_SHINY = "shiny"
        const val CH_ALERT = "alert"
        const val CH_INFO = "info"
        private const val ID_SERVICE = 1
        private val RUNNING: Set<String?> = setOf("running", "reconnecting", "connecting")
        private val nextId = java.util.concurrent.atomic.AtomicInteger(100)

        fun start(context: Context) {
            ContextCompat.startForegroundService(context, Intent(context, AlertService::class.java))
        }

        fun stop(context: Context) {
            context.stopService(Intent(context, AlertService::class.java))
        }

        fun reconnect(context: Context) {
            ContextCompat.startForegroundService(
                context, Intent(context, AlertService::class.java).setAction(ACTION_RECONNECT))
        }

        fun createChannels(context: Context) {
            val nm = context.getSystemService(NotificationManager::class.java)
            nm.createNotificationChannel(NotificationChannel(
                CH_SHINY, "이로치 발견", NotificationManager.IMPORTANCE_HIGH).apply {
                description = "이로치 의심으로 매크로가 멈췄을 때"
                enableVibration(true)
                vibrationPattern = longArrayOf(0, 400, 200, 400, 200, 800)
            })
            nm.createNotificationChannel(NotificationChannel(
                CH_ALERT, "매크로 멈춤·오류", NotificationManager.IMPORTANCE_HIGH).apply {
                description = "화면 확인 필요, 연결 끊김, 오류로 멈춤 등"
            })
            nm.createNotificationChannel(NotificationChannel(
                CH_INFO, "기타 알림", NotificationManager.IMPORTANCE_DEFAULT))
            nm.createNotificationChannel(NotificationChannel(
                CH_SERVICE, "알림 대기 (상주)", NotificationManager.IMPORTANCE_MIN).apply {
                description = "알림을 받기 위해 항상 떠 있는 알림. 꺼 두어도 돼요"
                setShowBadge(false)
            })
        }

        fun openAppIntent(context: Context): PendingIntent = PendingIntent.getActivity(
            context, 0,
            Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )

        @android.annotation.SuppressLint("MissingPermission")
        fun show(context: Context, title: String, text: String, channel: String, image: Bitmap? = null) {
            if (Build.VERSION.SDK_INT >= 33 &&
                ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED) return
            val b = NotificationCompat.Builder(context, channel)
                .setSmallIcon(R.drawable.ic_stat)
                .setContentTitle(title)
                .setContentText(text)
                .setAutoCancel(true)
                .setContentIntent(openAppIntent(context))
                .setPriority(
                    if (channel == CH_INFO) NotificationCompat.PRIORITY_DEFAULT
                    else NotificationCompat.PRIORITY_HIGH)
                .setCategory(
                    if (channel == CH_INFO) NotificationCompat.CATEGORY_STATUS
                    else NotificationCompat.CATEGORY_ALARM)
            if (image != null) {
                b.setLargeIcon(image)
                b.setStyle(NotificationCompat.BigPictureStyle().bigPicture(image).setSummaryText(text))
            } else {
                b.setStyle(NotificationCompat.BigTextStyle().bigText(text))
            }
            NotificationManagerCompat.from(context).notify(nextId.getAndIncrement(), b.build())
        }
    }
}

fun stateText(state: String) = when (state) {
    "running" -> "실행 중"
    "paused" -> "일시정지"
    "shiny" -> "★ 이로치 의심 ★"
    "check" -> "화면 확인 필요"
    "connecting" -> "스위치 연결 중"
    "pairing" -> "새 연결 필요"
    "reconnecting" -> "다시 연결 중"
    "stopped" -> "꺼짐"
    else -> state
}
