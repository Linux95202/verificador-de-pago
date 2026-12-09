package pe.verificador.prexpesync

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.ConnectivityManager
import android.net.Network
import android.os.Build
import android.os.PowerManager
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import org.json.JSONObject
import java.util.concurrent.Executors

/**
 * Servicio ultra-optimizado en segundo plano:
 * - 0% CPU en reposo: sin timers ni polling; solo despierta cuando llega una notificación del medio elegido.
 * - Solo escucha el callback de red cuando hay envíos pendientes en cola.
 * - Respeta pausa manual ("Detener servicio") para 0 consumo cuando no se usa.
 * - Usa WakeLock breve (10s) al enviar pagos para evitar demoras en Samsung/Doze.
 */
class PrexpeNotificationService : NotificationListenerService() {

    private val io = Executors.newSingleThreadExecutor()
    private var netCallback: ConnectivityManager.NetworkCallback? = null

    override fun onListenerConnected() {
        if (isPaused(this)) {
            stopForegroundCompat()
            unregisterNetworkFlush()
            return
        }
        startForegroundCompat()
        Store.log(this, "Servicio activo en segundo plano (optimizado)")
        if (Store.queueSize(this) > 0) registerNetworkFlush()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_PAUSE || isPaused(this)) {
            unregisterNetworkFlush()
            stopForegroundCompat()
            stopSelf()
            return START_NOT_STICKY
        }
        startForegroundCompat()
        if (Store.queueSize(this) > 0) registerNetworkFlush()
        return START_STICKY
    }

    override fun onTaskRemoved(rootIntent: Intent?) {
        if (isPaused(this)) {
            stopForegroundCompat()
            stopSelf()
            super.onTaskRemoved(rootIntent)
            return
        }
        startForegroundCompat()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {
            try {
                requestRebind(ComponentName(this, PrexpeNotificationService::class.java))
            } catch (_: Exception) {}
        }
        super.onTaskRemoved(rootIntent)
    }

    override fun onListenerDisconnected() {
        unregisterNetworkFlush()
        if (isPaused(this)) return
        Store.log(this, "Servicio desconectado, solicitando reconexión...")
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {
            requestRebind(ComponentName(this, PrexpeNotificationService::class.java))
        }
    }

    private fun startForegroundCompat() {
        try {
            val nm = getSystemService(Context.NOTIFICATION_SERVICE) as? NotificationManager ?: return
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                val ch = NotificationChannel(
                    CHANNEL_ID,
                    "Servicio de Pagos",
                    NotificationManager.IMPORTANCE_MIN
                ).apply {
                    description = "Mantiene activa la detección rápida de pagos en segundo plano"
                    setShowBadge(false)
                }
                nm.createNotificationChannel(ch)
            }
            val openIntent = Intent(this, MainActivity::class.java)
            val pi = PendingIntent.getActivity(
                this,
                0,
                openIntent,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
            )
            val prov = Store.get(this, "provider", "prexpe").uppercase()
            val notif = Notification.Builder(this, CHANNEL_ID)
                .setContentTitle("Prexpe Sync activo • $prov")
                .setContentText("Escuchando pagos en segundo plano (0% reposo)")
                .setSmallIcon(android.R.drawable.stat_notify_sync)
                .setOngoing(true)
                .setContentIntent(pi)
                .build()
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                startForeground(NOTIF_ID, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
            } else {
                startForeground(NOTIF_ID, notif)
            }
        } catch (_: Exception) {
            // Si falta POST_NOTIFICATIONS en Android 13+, el NotificationListener sigue operando.
        }
    }

    private fun stopForegroundCompat() {
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {
                stopForeground(Service.STOP_FOREGROUND_REMOVE)
            } else {
                @Suppress("DEPRECATION")
                stopForeground(true)
            }
        } catch (_: Exception) {}
    }

    private fun registerNetworkFlush() {
        if (netCallback != null) return
        val cm = getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager ?: return
        val ctx = applicationContext
        val cb = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                if (!isPaused(ctx) && Store.queueSize(ctx) > 0) {
                    io.execute {
                        flushQueue(ctx)
                        if (Store.queueSize(ctx) == 0) unregisterNetworkFlush()
                    }
                } else {
                    unregisterNetworkFlush()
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
        if (sbn == null || sbn.packageName == packageName || isPaused(this)) return
        val n = sbn.notification ?: return
        if (n.flags and Notification.FLAG_GROUP_SUMMARY != 0) return
        val extras = n.extras ?: return

        // Filtrar ESTRICTAMENTE antes de extraer textos largos o escribir en disco
        val title = extras.getCharSequence(Notification.EXTRA_TITLE)?.toString().orEmpty()
        val provider = Store.get(this, "provider", "prexpe").lowercase()
        if (!matchesProvider(provider, sbn.packageName, title)) return

        val big = extras.getCharSequence(Notification.EXTRA_BIG_TEXT)?.toString()
        val text = (big ?: extras.getCharSequence(Notification.EXTRA_TEXT)?.toString()).orEmpty()
        if (title.isBlank() && text.isBlank()) return

        val now = System.currentTimeMillis()
        if (Store.isDuplicate("$provider|${sbn.packageName}|$title|$text", now)) return

        Store.rememberSeen(this, "${provider.uppercase()} | ${title.take(35)} | ${text.take(45)}")

        val payload = JSONObject()
            .put("provider", provider)
            .put("package", sbn.packageName)
            .put("title", title)
            .put("text", text)
            .put("posted_at_ms", sbn.postTime)
            .toString()

        Store.log(this, "[$provider] Notificación: ${text.take(65)}")
        val ctx = applicationContext
        io.execute {
            deliver(ctx, payload)
            if (Store.queueSize(ctx) > 0) registerNetworkFlush() else unregisterNetworkFlush()
        }
    }

    private fun matchesProvider(provider: String, pkg: String, title: String): Boolean {
        val haystack = "${pkg.lowercase()} ${title.lowercase()}"
        val tokens = when (provider) {
            "yape" -> listOf("yape", "yapeapp")
            "ligo" -> listOf("ligo", "tarjetasperuanas")
            else -> listOf("prexpe", "prex")
        }
        return tokens.any { haystack.contains(it) }
    }

    override fun onDestroy() {
        unregisterNetworkFlush()
        io.shutdown()
        super.onDestroy()
    }

    companion object {
        private const val CHANNEL_ID = "prexpe_sync_bg"
        private const val NOTIF_ID = 1042
        const val ACTION_PAUSE = "pe.verificador.prexpesync.ACTION_PAUSE"

        fun isPaused(ctx: Context): Boolean = Store.get(ctx, "service_paused", "false") == "true"

        fun pause(ctx: Context) {
            Store.put(ctx, "service_paused", "true")
            Store.log(ctx, "Servicio detenido manualmente por el usuario")
            try {
                val i = Intent(ctx, PrexpeNotificationService::class.java).apply { action = ACTION_PAUSE }
                ctx.startService(i)
            } catch (_: Exception) {}
        }

        fun resume(ctx: Context) {
            Store.put(ctx, "service_paused", "false")
            Store.log(ctx, "Servicio reanudado en segundo plano")
            ensureForeground(ctx)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {
                try {
                    requestRebind(ComponentName(ctx, PrexpeNotificationService::class.java))
                } catch (_: Exception) {}
            }
        }

        fun ensureForeground(ctx: Context) {
            if (isPaused(ctx)) return
            try {
                val i = Intent(ctx, PrexpeNotificationService::class.java)
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    ctx.startForegroundService(i)
                } else {
                    ctx.startService(i)
                }
            } catch (_: Exception) {}
        }

        private fun withWakeLock(ctx: Context, block: () -> Unit) {
            val pm = ctx.getSystemService(Context.POWER_SERVICE) as? PowerManager
            val wl = pm?.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "PrexpeSync::SendLock")
            try {
                wl?.acquire(10_000L)
                block()
            } finally {
                try {
                    if (wl?.isHeld == true) wl.release()
                } catch (_: Exception) {}
            }
        }

        fun deliver(ctx: Context, payload: String) = withWakeLock(ctx) {
            var r = Sender.post(ctx, payload)
            if (!r.delivered && !r.permanent) {
                try { Thread.sleep(600L) } catch (_: InterruptedException) {}
                r = Sender.post(ctx, payload)
            }
            when {
                r.delivered -> {
                    Store.log(ctx, "OK enviado: ${summarize(r.message)}")
                    if (Store.queueSize(ctx) > 0) flushQueue(ctx)
                }
                r.permanent -> Store.log(ctx, "ERROR rechazado: ${r.message}")
                else -> {
                    Store.enqueue(ctx, payload)
                    Store.log(ctx, "EN COLA (reintento al volver red): ${r.message}")
                }
            }
        }

        fun flushQueue(ctx: Context) {
            val items = Store.takeQueue(ctx)
            if (items.isEmpty()) return
            withWakeLock(ctx) {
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
        }

        private fun summarize(json: String): String = try {
            val o = JSONObject(json)
            if (o.optBoolean("parsed")) {
                val fecha = o.optString("tx_date")
                val hora = o.optString("tx_time")
                val amt = String.format(java.util.Locale.US, "%.2f", o.optDouble("amount"))
                val autoArr = o.optJSONArray("auto_confirmed_orders")
                val autoTag = if (autoArr != null && autoArr.length() > 0) {
                    " • APROBADO=${autoArr.optString(0)}"
                } else ""
                "$fecha $hora • ${o.optString("currency")} $amt (${o.optString("direction")})" +
                    " • guardado=${o.optBoolean("saved")}$autoTag"
            } else {
                "ignorada: ${o.optString("reason")}"
            }
        } catch (e: Exception) {
            json.take(80)
        }
    }
}
