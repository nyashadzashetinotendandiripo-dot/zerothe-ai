package ai.zerothebot.app.accessibility

import android.content.Context
import android.content.Intent
import android.os.Build
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.bridge.WritableMap
import com.facebook.react.bridge.WritableNativeMap

/**
 * JS bridge for the one-tap phone tunnel (see EgressTunnelService).
 * start() stores the server base + session token app-privately and starts
 * the foreground service; the service (re)connects by itself afterwards.
 */
class EgressModule(reactContext: ReactApplicationContext) : ReactContextBaseJavaModule(reactContext) {

    override fun getName(): String = "ZerotheBotEgress"

    @ReactMethod
    fun start(baseUrl: String, token: String, promise: Promise) {
        try {
            val ctx = reactApplicationContext
            ctx.getSharedPreferences("zerothebot-egress", Context.MODE_PRIVATE)
                .edit().putString("baseUrl", baseUrl).putString("token", token).putBoolean("on", true).apply()
            val intent = Intent(ctx, EgressTunnelService::class.java)
            intent.putExtra("baseUrl", baseUrl)
            intent.putExtra("token", token)
            if (Build.VERSION.SDK_INT >= 26) {
                ctx.startForegroundService(intent)
            } else {
                ctx.startService(intent)
            }
            promise.resolve(true)
        } catch (e: Exception) {
            promise.reject("EGRESS_START_FAILED", e.message ?: "start failed")
        }
    }

    @ReactMethod
    fun stop(promise: Promise) {
        try {
            val ctx = reactApplicationContext
            ctx.getSharedPreferences("zerothebot-egress", Context.MODE_PRIVATE)
                .edit().putBoolean("on", false).apply()
            ctx.stopService(Intent(ctx, EgressTunnelService::class.java))
            promise.resolve(true)
        } catch (e: Exception) {
            promise.reject("EGRESS_STOP_FAILED", e.message ?: "stop failed")
        }
    }

    @ReactMethod
    fun status(promise: Promise) {
        try {
            val prefs = reactApplicationContext.getSharedPreferences("zerothebot-egress", Context.MODE_PRIVATE)
            val out: WritableMap = WritableNativeMap()
            out.putBoolean("running", EgressTunnelService.running)
            out.putBoolean("connected", EgressTunnelService.connected)
            out.putBoolean("on", prefs.getBoolean("on", false))
            promise.resolve(out)
        } catch (e: Exception) {
            promise.reject("EGRESS_STATUS_FAILED", e.message ?: "status failed")
        }
    }
}
