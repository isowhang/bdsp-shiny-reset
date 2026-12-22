package com.isowhang.home

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/** 휴대폰을 켜거나 앱을 업데이트하면 알림 서비스를 다시 띄운다 */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val p = Prefs(context)
        if (p.alertsEnabled && p.ntfyTopic.isNotEmpty()) {
            runCatching { AlertService.start(context) }
        }
    }
}
