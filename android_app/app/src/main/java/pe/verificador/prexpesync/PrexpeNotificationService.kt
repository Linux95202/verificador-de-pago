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
        if (!matchesFilter(sbn.packageName, title)) return

        val now = System.currentTimeMillis()
        if (Store.isDuplicate("${sbn.packageName}|$title|$text", now)) return

        val payload = JSONObject()
            .put("package", sbn.packageName)
            .put("title", title)
            .put("text", text)
            .put("posted_at_ms", sbn.postTime)
            .toString()

        Store.log(this, "Notificación: ${text.take(70)}")
        val ctx = applicationContext
        io.execute { deliver(ctx, payload) }
    }

    private fun matchesFilter(pkg: String, title: String): Boolean {
        val filters = Store.get(this, "filter", "prexpe")
            .lowercase().split(",").map { it.trim() }.filter { it.isNotEmpty() }
        if (filters.isEmpty()) return true
        val haystack = "${pkg.lowercase()} ${title.lowercase()}"
        return filters.any { haystack.contains(it) }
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
                "${o.optString("currency")} ${o.optDouble("amount")} ${o.optString("direction")}" +
                    " (guardado=${o.optBoolean("saved")})"
            } else {
                "ignorada: ${o.optString("reason")}"
            }
        } catch (e: Exception) {
            json.take(80)
        }
    }
}
