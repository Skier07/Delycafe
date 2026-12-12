package com.example.delycafe

import android.app.Service
import android.content.Intent
import android.os.IBinder
import io.flutter.plugin.common.MethodChannel

// Disabled manifest component in builds without the RuStore SDK.
class DelyPushService : Service() {
    override fun onBind(intent: Intent?): IBinder? = null
}

object RuPush {
    const val configured = false
    fun token(result: MethodChannel.Result) = result.success(null)
    fun clear(result: MethodChannel.Result) = result.success(null)
}
