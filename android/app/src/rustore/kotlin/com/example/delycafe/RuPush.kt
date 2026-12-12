package com.example.delycafe

import io.flutter.plugin.common.MethodChannel
import ru.rustore.sdk.core.feature.model.FeatureAvailabilityResult
import ru.rustore.sdk.pushclient.RuStorePushClient
import ru.rustore.sdk.pushclient.messaging.model.RemoteMessage
import ru.rustore.sdk.pushclient.messaging.service.RuStoreMessagingService

object RuPush {
    const val configured = true

    fun token(result: MethodChannel.Result) {
        RuStorePushClient.checkPushAvailability()
            .addOnSuccessListener { state ->
                if (state is FeatureAvailabilityResult.Available) {
                    RuStorePushClient.getToken()
                        .addOnSuccessListener { result.success(it) }
                        .addOnFailureListener { result.success(null) }
                } else result.success(null)
            }.addOnFailureListener { result.success(null) }
    }

    fun clear(result: MethodChannel.Result) {
        RuStorePushClient.deleteToken()
            .addOnSuccessListener { result.success(null) }
            .addOnFailureListener { result.success(null) }
    }
}

class DelyPushService : RuStoreMessagingService() {
    override fun onMessageReceived(message: RemoteMessage) {
        val key = message.messageId ?: return
        val id = message.data["delivery_id"] ?: return
        if (key.length > 256 || id.length != 36) return
        val prefs = getSharedPreferences("push_opens", MODE_PRIVATE)
        val edit = prefs.edit()
        if (prefs.all.size >= 100) edit.clear()
        edit.putString(key, id).apply()
    }
}
