package pe.verificador.prexpesync

import android.app.Activity
import android.content.Intent
import android.graphics.Color
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.text.InputType
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import org.json.JSONObject

class MainActivity : Activity() {

    private lateinit var urlInput: EditText
    private lateinit var keyInput: EditText
    private lateinit var secretInput: EditText
    private lateinit var filterInput: EditText
    private lateinit var statusView: TextView
    private lateinit var logView: TextView
    private lateinit var seenView: TextView

    private val handler = Handler(Looper.getMainLooper())
    private val ticker = object : Runnable {
        override fun run() {
            refresh()
            handler.postDelayed(this, 3000)
        }
    }

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()

    private fun label(text: String, size: Float = 13f, color: Int = Color.LTGRAY) =
        TextView(this).apply {
            this.text = text
            textSize = size
            setTextColor(color)
            setPadding(0, dp(10), 0, dp(4))
        }

    private fun field(hint: String, value: String, password: Boolean = false) =
        EditText(this).apply {
            this.hint = hint
            setText(value)
            setSingleLine()
            setTextColor(Color.WHITE)
            setHintTextColor(Color.GRAY)
            inputType = if (password) {
                InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            } else {
                InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            }
        }

    private fun button(text: String, onClick: () -> Unit) =
        Button(this).apply {
            this.text = text
            isAllCaps = false
            setOnClickListener { onClick() }
        }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(24), dp(16), dp(24))
            setBackgroundColor(Color.BLACK)
        }

        root.addView(label("Prexpe Sync", 24f, Color.WHITE))
        root.addView(label("Envía las notificaciones de Prexpe a tu panel de forma automática.", 13f, Color.GRAY))

        statusView = label("", 14f, Color.WHITE)
        root.addView(statusView)

        urlInput = field("https://verificador-de-pago.vercel.app", Store.get(this, "url"))
        keyInput = field("pk_prexpe_...", Store.get(this, "key"))
        secretInput = field("sk_prexpe_...", Store.get(this, "secret"), password = true)
        filterInput = field("prexpe", Store.get(this, "filter", "prexpe"))

        root.addView(label("URL del panel (Vercel)"))
        root.addView(urlInput)
        root.addView(label("API Key"))
        root.addView(keyInput)
        root.addView(label("API Secret"))
        root.addView(secretInput)
        root.addView(label("Filtro de app (paquete o título; separa con comas)"))
        root.addView(filterInput)

        root.addView(button("Guardar configuración") {
            saveConfig()
            toast("Configuración guardada")
        })
        root.addView(button("1) Dar acceso a notificaciones") {
            startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))
        })
        root.addView(button("2) Quitar restricción de batería") {
            startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
        })
        root.addView(button("Probar conexión con el panel") { testConnection() })
        root.addView(button("Reintentar envíos pendientes") {
            Thread { PrexpeNotificationService.flushQueue(applicationContext) }.start()
        })

        root.addView(label("Bitácora", 16f, Color.WHITE))
        logView = label("", 12f, Color.LTGRAY)
        root.addView(logView)

        root.addView(label("Últimas notificaciones vistas (para ajustar el filtro)", 14f, Color.WHITE))
        seenView = label("", 12f, Color.GRAY)
        root.addView(seenView)

        setContentView(ScrollView(this).apply {
            setBackgroundColor(Color.BLACK)
            addView(root)
        })
    }

    override fun onResume() {
        super.onResume()
        handler.post(ticker)
    }

    override fun onPause() {
        handler.removeCallbacks(ticker)
        super.onPause()
    }

    private fun saveConfig() {
        Store.put(this, "url", urlInput.text.toString().trim())
        Store.put(this, "key", keyInput.text.toString().trim())
        Store.put(this, "secret", secretInput.text.toString().trim())
        Store.put(this, "filter", filterInput.text.toString().trim())
    }

    private fun listenerEnabled(): Boolean {
        val flat = Settings.Secure.getString(contentResolver, "enabled_notification_listeners")
            ?: return false
        return flat.contains(packageName)
    }

    private fun refresh() {
        val access = if (listenerEnabled()) "ACTIVO" else "NO ACTIVADO (usa el botón 1)"
        statusView.text = "Acceso a notificaciones: $access\n" +
            "Envíos pendientes en cola: ${Store.queueSize(this)}"
        logView.text = Store.get(this, "log").ifBlank { "Sin eventos todavía." }
        seenView.text = Store.get(this, "seen").ifBlank { "Aún no se ha visto ninguna notificación." }
    }

    private fun testConnection() {
        saveConfig()
        val ctx = applicationContext
        val body = JSONObject()
            .put("package", "test")
            .put("title", "Prexpe")
            .put("text", "Recibiste S/ 1.00 de PRUEBA")
            .put("dry_run", true)
            .toString()
        Thread {
            val r = Sender.post(ctx, body)
            val msg = if (r.delivered) {
                "Conexión OK: el panel respondió correctamente"
            } else {
                "Falló: ${r.message}"
            }
            Store.log(ctx, "Prueba: $msg")
            runOnUiThread { toast(msg) }
        }.start()
    }

    private fun toast(msg: String) = Toast.makeText(this, msg, Toast.LENGTH_LONG).show()
}
