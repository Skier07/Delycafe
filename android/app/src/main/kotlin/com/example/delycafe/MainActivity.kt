package com.example.delycafe

import android.app.NotificationManager
import android.content.Intent
import android.os.Build
import io.flutter.embedding.android.FlutterFragmentActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

class MainActivity : FlutterFragmentActivity() {
    private var channel: MethodChannel? = null
    private var pending: MethodChannel.Result? = null

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        channel = MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "delycafe/push")
        channel?.setMethodCallHandler { call, result ->
            when (call.method) {
                "hasFirebase" -> result.success(BuildConfig.HAS_FIREBASE)
                "hasRuStore" -> result.success(RuPush.configured)
                "ruToken" -> RuPush.token(result)
                "deleteRuToken" -> RuPush.clear(result)
                "initial" -> result.success(opened(intent))
                "authorized" -> result.success(authorized())
                "request" -> {
                    if (Build.VERSION.SDK_INT >= 33 && !authorized() && pending == null) {
                        pending = result
                        requestPermissions(arrayOf(android.Manifest.permission.POST_NOTIFICATIONS), 4821)
                    } else result.success(authorized())
                }
                else -> result.notImplemented()
            }
        }
    }

    private fun authorized() =
        getSystemService(NotificationManager::class.java)?.areNotificationsEnabled() == true

    override fun onRequestPermissionsResult(code: Int, permissions: Array<out String>, results: IntArray) {
        super.onRequestPermissionsResult(code, permissions, results)
        if (code == 4821) {
            pending?.success(authorized())
            pending = null
        }
    }

    private fun opened(source: Intent?): String? {
        val key = source?.getStringExtra("vkpns.analytics_payload.message_id") ?: return null
        val prefs = getSharedPreferences("push_opens", MODE_PRIVATE)
        val id = prefs.getString(key, null)
        prefs.edit().remove(key).apply()
        return id
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        opened(intent)?.let { channel?.invokeMethod("opened", it) }
    }
}
