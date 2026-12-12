package com.example.delycafe

import io.flutter.plugin.common.MethodChannel

object RuPush {
    const val configured = false
    fun token(result: MethodChannel.Result) = result.success(null)
    fun clear(result: MethodChannel.Result) = result.success(null)
}
