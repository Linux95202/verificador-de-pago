package pe.verificador.prexpesync

import android.app.Notification
import android.content.ComponentName
import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.os.Build
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import org.json.JSONObject
import java.util.concurrent.Executors

/**
 * Servicio ultra-ligero (0% CPU en reposo):
 * - No usa timers ni polling en segundo plano.
 * - Solo despierta al recibir una notificación o cuando vuelve el internet (si hay cola).
 */
class PrexpeNotificationService : NotificationListenerService() {

    private val io = Executors.newSingleThreadExecutor()
    private var netCallback: ConnectivityManager.NetworkCallback? = null

    override fun onListenerConnected() {
        Store.log(this, "Servicio activo en segundo plano (modo ahorro batería)")
        registerNetworkFlush()
    }

    override fun onListenerDisconnected() {
        Store.log(this, "Servicio desconectado, solicitando reconexión...")
        unregisterNetworkFlush()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {
            requestRebind(ComponentName(this, PrexpeNotificationService::class.java))
        }
    }

    private fun registerNetworkFlush() {
        if (netCallback != null) return
        val cm = getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager ?: return
        val ctx = applicationContext
        val cb = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                if (Store.queueSize(ctx) > 0) {
                    io.execute { flushQueue(ctx) }
                }
            }
        }
        try {
            cm.registerDefaultNetworkCallback(cb)
            netCallback = cb
        } catch (_: Exception) {}
    }

    private fun unregisterNetworkFlush() {
        val cb = netCallback ?: return
        val cm = getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager ?: return
        try {
            cm.unregisterNetworkCallback(cb)
        } catch (_: Exception) {}
        netCallback = null
    }

    override fun onNotificationPosted(sbn: StatusBarNotification?) {
        if (sbn == null || sbn.packageName == packageName) return
        val n = sbn.notification ?: return
        if (n.flags and Notification.FLAG_GROUP_SUMMARY != 0) return
        val extras = n.extras ?: return

        val title = extras.getCharSequence(Notification.EXTRA_TITLE)?.toString().orEmpty()
        val big = extras.getCharSequence(Notification.EXTRA_BIG_TEXT)?.toString()
        val text = (big ?: extras.getCharSequence(Notification.EXTRA_TEXT)?.toString()).orEmpty()
        if (title.isBlank() && text.isBlank()) return

        Store.rememberSeen(this, "${sbn.packageName} | ${title.take(40)}")
        val provider = Store.get(this, "provider", "prexpe").lowercase()
        if (!matchesProvider(provider, sbn.packageName, title)) return

        val now = System.currentTimeMillis()
        if (Store.isDuplicate("$provider|${sbn.packageName}|$title|$text", now)) return

        val payload = JSONObject()
            .put("provider", provider)
            .put("package", sbn.packageName)
            .put("title", title)
            .put("text", text)
            .put("posted_at_ms", sbn.postTime)
            .toString()

        Store.log(this, "[$provider] Notificación: ${text.take(65)}")
        val ctx = applicationContext
        io.execute { deliver(ctx, payload) }
    }

    private fun matchesProvider(provider: String, pkg: String, title: String): Boolean {
        val haystack = "${pkg.lowercase()} ${title.lowercase()}"
        val custom = Store.get(this, "filter", "")
            .lowercase().split(",").map { it.trim() }.filter { it.isNotEmpty() }

        val providerTokens = when (provider) {
            "yape" -> listOf("yape", "yapeapp")
            "ligo" -> listOf("ligo", "tarjetasperuanas")
            else -> listOf("prexpe")
        }
        val tokens = if (custom.isNotEmpty()) custom else providerTokens
        return tokens.any { haystack.contains(it) }
    }

    override fun onDestroy() {
        unregisterNetworkFlush()
        io.shutdown()
        super.onDestroy()
    }

    companion object {
        fun deliver(ctx: Context, payload: String) {
            val r = Sender.post(ctx, payload)
            when {
                r.delivered -> {
                    Store.log(ctx, "OK enviado: ${summarize(r.message)}")
                    if (Store.queueSize(ctx) > 0) flushQueue(ctx)
                }
                r.permanent -> Store.log(ctx, "ERROR rechazado: ${r.message}")
                else -> {
                    Store.enqueue(ctx, payload)
                    Store.log(ctx, "EN COLA (se enviará al volver red): ${r.message}")
                }
            }
        }

        fun flushQueue(ctx: Context) {
            val items = Store.takeQueue(ctx)
            if (items.isEmpty()) return
            var sent = 0
            var pending = 0
            for (p in items) {
                val r = Sender.post(ctx, p)
                if (r.delivered) {
                    sent++
                } else if (!r.permanent) {
                    Store.enqueue(ctx, p)
                    pending++
                }
            }
            Store.log(ctx, "Cola: $sent enviados, $pending pendientes")
        }

        private fun summarize(json: String): String = try {
            val o = JSONObject(json)
            if (o.optBoolean("parsed")) {
                val fecha = o.optString("tx_date")
                val hora = o.optString("tx_time")
                val amt = String.format(java.util.Locale.US, "%.2f", o.optDouble("amount"))
                "$fecha $hora • ${o.optString("currency")} $amt (${o.optString("direction")})" +
                    " • guardado=${o.optBoolean("saved")}"
            } else {
                "ignorada: ${o.optString("reason")}"
            }
        } catch (e: Exception) {
            json.take(80)
        }
    }
}
