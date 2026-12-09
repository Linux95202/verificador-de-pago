package pe.verificador.prexpesync

import android.Manifest
import android.app.Activity
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.provider.Settings
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.AdapterView
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.EditText
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.TextView
import android.widget.Toast
import org.json.JSONObject

class MainActivity : Activity() {

    private lateinit var urlInput: EditText
    private lateinit var tokenInput: EditText
    private lateinit var providerSpinner: Spinner
    private lateinit var statusPill: TextView
    private lateinit var queueView: TextView
    private lateinit var logView: TextView
    private lateinit var seenView: TextView

    // Controles de la pestaña Permisos (checks 1 por 1 + pausa)
    private lateinit var permSummaryBanner: TextView
    private lateinit var permNotifBadge: TextView
    private lateinit var permBatteryBadge: TextView
    private lateinit var permPostBadge: TextView
    private lateinit var permPostBtn: Button
    private lateinit var toggleServiceBtn: Button

    private lateinit var tabInicioBtn: Button
    private lateinit var tabConexionBtn: Button
    private lateinit var tabPermisosBtn: Button
    private lateinit var panelInicio: LinearLayout
    private lateinit var panelConexion: LinearLayout
    private lateinit var panelPermisos: LinearLayout

    private val providers = arrayOf("Prexpe", "Yape", "Ligo")
    private val providerKeys = arrayOf("prexpe", "yape", "ligo")

    private val handler = Handler(Looper.getMainLooper())
    private val ticker = object : Runnable {
        override fun run() {
            refresh()
            handler.postDelayed(this, 5000)
        }
    }

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()

    private fun boxBg(fill: Int, stroke: Int, radiusDp: Int = 14) = GradientDrawable().apply {
        setColor(fill)
        setStroke(dp(1), stroke)
        cornerRadius = dp(radiusDp).toFloat()
    }

    private fun card(content: LinearLayout.() -> Unit): LinearLayout {
        return LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = boxBg(Color.parseColor("#0D0D0D"), Color.parseColor("#242424"), 16)
            setPadding(dp(16), dp(16), dp(16), dp(16))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dp(14) }
            content()
        }
    }

    private fun label(text: String, size: Float = 12f, color: String = "#9A9A9A", bold: Boolean = false) =
        TextView(this).apply {
            this.text = text
            textSize = size
            setTextColor(Color.parseColor(color))
            if (bold) setTypeface(null, Typeface.BOLD)
            setPadding(0, dp(4), 0, dp(4))
        }

    private fun field(hint: String, value: String, secret: Boolean = false) =
        EditText(this).apply {
            this.hint = hint
            setText(value)
            setSingleLine()
            textSize = 14f
            setTextColor(Color.WHITE)
            setHintTextColor(Color.parseColor("#5C5C5C"))
            background = boxBg(Color.parseColor("#030303"), Color.parseColor("#2B2B2B"), 10)
            setPadding(dp(12), dp(11), dp(12), dp(11))
            inputType = if (secret) {
                InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            } else {
                InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            }
        }

    private fun btn(text: String, primary: Boolean = true, onClick: () -> Unit) =
        Button(this).apply {
            this.text = text
            isAllCaps = false
            textSize = 14f
            setTypeface(null, Typeface.BOLD)
            setTextColor(if (primary) Color.BLACK else Color.WHITE)
            background = boxBg(
                Color.parseColor(if (primary) "#FFFFFF" else "#171717"),
                Color.parseColor(if (primary) "#FFFFFF" else "#2F2F2F"),
                10
            )
            setPadding(dp(14), dp(11), dp(14), dp(11))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = dp(10) }
            setOnClickListener { onClick() }
        }

    private fun permRow(title: String): Pair<LinearLayout, TextView> {
        val row = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = dp(4) }
        }
        row.addView(label(title, 14f, "#FFFFFF", bold = true).apply {
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        })
        val badge = TextView(this).apply {
            textSize = 11f
            setTypeface(null, Typeface.BOLD)
            setPadding(dp(10), dp(4), dp(10), dp(4))
        }
        row.addView(badge)
        return row to badge
    }

    private fun setPermBadge(badge: TextView, ok: Boolean) {
        badge.text = if (ok) "✓ ACTIVO" else "PENDIENTE"
        badge.setTextColor(Color.parseColor(if (ok) "#000000" else "#F59E0B"))
        badge.background = boxBg(
            Color.parseColor(if (ok) "#FFFFFF" else "#1F1605"),
            Color.parseColor(if (ok) "#FFFFFF" else "#F59E0B"),
            99
        )
    }

    private fun tabButton(text: String, tabIndex: Int) = Button(this).apply {
        this.text = text
        isAllCaps = false
        textSize = 13f
        setTypeface(null, Typeface.BOLD)
        setPadding(dp(6), dp(9), dp(6), dp(9))
        layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply {
            if (tabIndex < 2) rightMargin = dp(6)
        }
        setOnClickListener { selectTab(tabIndex) }
    }

    private fun selectTab(index: Int) {
        val panels = arrayOf(panelInicio, panelConexion, panelPermisos)
        val buttons = arrayOf(tabInicioBtn, tabConexionBtn, tabPermisosBtn)
        for (i in 0..2) {
            val active = (i == index)
            panels[i].visibility = if (active) View.VISIBLE else View.GONE
            buttons[i].setTextColor(if (active) Color.BLACK else Color.parseColor("#9A9A9A"))
            buttons[i].background = boxBg(
                Color.parseColor(if (active) "#FFFFFF" else "#0D0D0D"),
                Color.parseColor(if (active) "#FFFFFF" else "#242424"),
                10
            )
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(22), dp(16), dp(28))
            setBackgroundColor(Color.BLACK)
        }

        // Encabezado con Logo
        val header = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        val logo = ImageView(this).apply {
            setImageResource(R.drawable.ic_launcher_foreground)
            background = boxBg(Color.parseColor("#0D0D0D"), Color.parseColor("#2A2A2A"), 14)
            layoutParams = LinearLayout.LayoutParams(dp(44), dp(44)).apply { rightMargin = dp(12) }
        }
        val titleCol = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        titleCol.addView(label("Prexpe Sync", 24f, "#FFFFFF", bold = true).apply { setPadding(0, 0, 0, 0) })
        titleCol.addView(label("Verificación automática de pagos (0% CPU en reposo).", 12f, "#8A8A8A").apply { setPadding(0, 0, 0, 0) })
        header.addView(logo)
        header.addView(titleCol)
        root.addView(header)

        // Barra de 3 Pestañas
        val tabBar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply {
                topMargin = dp(12)
                bottomMargin = dp(14)
            }
        }
        tabInicioBtn = tabButton("Inicio", 0)
        tabConexionBtn = tabButton("Conexión", 1)
        tabPermisosBtn = tabButton("Permisos", 2)
        tabBar.addView(tabInicioBtn)
        tabBar.addView(tabConexionBtn)
        tabBar.addView(tabPermisosBtn)
        root.addView(tabBar)

        // --- PESTAÑA 1: INICIO ---
        panelInicio = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        panelInicio.addView(card {
            val row = LinearLayout(this@MainActivity).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
            }
            row.addView(label("Estado del servicio", 15f, "#FFFFFF", bold = true).apply {
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            })
            statusPill = TextView(this@MainActivity).apply {
                textSize = 11f
                setTypeface(null, Typeface.BOLD)
                setPadding(dp(10), dp(5), dp(10), dp(5))
            }
            row.addView(statusPill)
            addView(row)
            queueView = label("", 12f, "#9A9A9A")
            addView(queueView)
        })
        panelInicio.addView(card {
            addView(label("Notificaciones Leídas (Fecha, Hora y Monto)", 15f, "#FFFFFF", bold = true))
            logView = label("", 12f, "#E5E5E5")
            addView(logView)
        })
        panelInicio.addView(card {
            addView(label("Últimas Alertas de Pago Detectadas", 14f, "#FFFFFF", bold = true))
            seenView = label("", 12f, "#8A8A8A")
            addView(seenView)
        })
        root.addView(panelInicio)

        // --- PESTAÑA 2: CONEXIÓN ---
        panelConexion = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        panelConexion.addView(card {
            addView(label("Conexión con el Panel", 15f, "#FFFFFF", bold = true))
            urlInput = field(
                "https://verificador-de-pago.vercel.app",
                Store.get(this@MainActivity, "url", "https://verificador-de-pago.vercel.app")
            )
            tokenInput = field("mob_prexpe_...", Store.get(this@MainActivity, "mobile_token"), secret = true)

            providerSpinner = Spinner(this@MainActivity).apply {
                background = boxBg(Color.parseColor("#030303"), Color.parseColor("#2B2B2B"), 10)
                setPadding(dp(8), dp(6), dp(8), dp(6))
                adapter = object : ArrayAdapter<String>(
                    this@MainActivity,
                    android.R.layout.simple_spinner_dropdown_item,
                    providers
                ) {
                    override fun getView(pos: Int, convertView: View?, parent: ViewGroup): View {
                        val v = super.getView(pos, convertView, parent) as TextView
                        v.setTextColor(Color.WHITE)
                        v.textSize = 14f
                        return v
                    }

                    override fun getDropDownView(pos: Int, convertView: View?, parent: ViewGroup): View {
                        val v = super.getDropDownView(pos, convertView, parent) as TextView
                        v.setBackgroundColor(Color.parseColor("#111111"))
                        v.setTextColor(Color.WHITE)
                        v.setPadding(dp(12), dp(12), dp(12), dp(12))
                        return v
                    }
                }
                val saved = Store.get(this@MainActivity, "provider", "prexpe").lowercase()
                val idx = providerKeys.indexOf(saved).let { if (it >= 0) it else 0 }
                setSelection(idx)
                onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
                    override fun onItemSelected(p: AdapterView<*>?, v: View?, pos: Int, id: Long) {
                        Store.put(this@MainActivity, "provider", providerKeys[pos])
                        refresh()
                    }

                    override fun onNothingSelected(p: AdapterView<*>?) {}
                }
            }

            addView(label("Medio de Pago Activo (solo leerá este medio)"))
            addView(providerSpinner)
            addView(label("URL del panel (Vercel)"))
            addView(urlInput)
            addView(label("Token Móvil (pestaña App Móvil del panel)"))
            addView(tokenInput)

            addView(btn("Guardar y Probar Conexión", primary = true) { testConnection() })
        })
        root.addView(panelConexion)

        // --- PESTAÑA 3: PERMISOS (1 por 1 con check + control de apagado) ---
        panelPermisos = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }

        permSummaryBanner = TextView(this).apply {
            textSize = 13f
            setTypeface(null, Typeface.BOLD)
            setPadding(dp(14), dp(12), dp(14), dp(12))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dp(14) }
        }
        panelPermisos.addView(permSummaryBanner)

        panelPermisos.addView(card {
            val (r1, b1) = permRow("1. Acceso a Notificaciones")
            permNotifBadge = b1
            addView(r1)
            addView(label("Necesario para leer las alertas de Prexpe, Yape o Ligo al instante.", 12f, "#8A8A8A"))
            addView(btn("Activar acceso a notificaciones", primary = true) {
                startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))
            })

            val (r2, b2) = permRow("2. Batería sin restricciones")
            permBatteryBadge = b2
            r2.setPadding(0, dp(10), 0, 0)
            addView(r2)
            addView(label("Evita que Samsung/Android pause el envío con la pantalla apagada.", 12f, "#8A8A8A"))
            addView(btn("Permitir sin restricción de batería", primary = false) {
                openBatteryOptimization()
            })

            val (r3, b3) = permRow("3. Notificación de servicio")
            permPostBadge = b3
            r3.setPadding(0, dp(10), 0, 0)
            addView(r3)
            addView(label("Mantiene el servicio activo en 2do plano aunque cierres la app.", 12f, "#8A8A8A"))
            permPostBtn = btn("Permitir notificación de estado", primary = false) {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                    requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 1001)
                }
            }
            addView(permPostBtn)
        })

        panelPermisos.addView(card {
            addView(label("Control de Batería y Segundo Plano", 15f, "#FFFFFF", bold = true))
            addView(label("Si no vas a recibir pagos, detén el servicio para que no vuelva a abrirse ni consuma batería.", 12f, "#8A8A8A"))
            toggleServiceBtn = btn("Detener servicio en 2do plano", primary = false) {
                if (PrexpeNotificationService.isPaused(this@MainActivity)) {
                    PrexpeNotificationService.resume(this@MainActivity)
                    toast("Servicio reanudado en 2do plano")
                } else {
                    PrexpeNotificationService.pause(this@MainActivity)
                    toast("Servicio detenido. No consumirá batería.")
                }
                refresh()
            }
            addView(toggleServiceBtn)
            addView(btn("Reintentar envíos pendientes", primary = false) {
                Thread { PrexpeNotificationService.flushQueue(applicationContext) }.start()
                toast("Revisando cola...")
            })
            addView(label("Tip Samsung One UI: Ajustes → Batería → Límites de uso en segundo plano → 'Apps que nunca se suspenden' → agrega Prexpe Sync.", 11f, "#737373"))
        })
        root.addView(panelPermisos)

        selectTab(0)

        setContentView(ScrollView(this).apply {
            setBackgroundColor(Color.BLACK)
            addView(root)
        })
    }

    private fun openBatteryOptimization() {
        try {
            val i = Intent(
                Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
                Uri.parse("package:$packageName")
            )
            startActivity(i)
        } catch (_: Exception) {
            startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
        }
    }

    override fun onResume() {
        super.onResume()
        if (listenerEnabled() && !PrexpeNotificationService.isPaused(this)) {
            PrexpeNotificationService.ensureForeground(this)
        }
        handler.post(ticker)
    }

    override fun onPause() {
        handler.removeCallbacks(ticker)
        super.onPause()
    }

    private fun saveConfig() {
        val pos = providerSpinner.selectedItemPosition.coerceIn(0, providerKeys.lastIndex)
        Store.put(this, "provider", providerKeys[pos])
        Store.put(this, "url", urlInput.text.toString().trim())
        Store.put(this, "mobile_token", tokenInput.text.toString().trim())
    }

    private fun listenerEnabled(): Boolean {
        val flat = Settings.Secure.getString(contentResolver, "enabled_notification_listeners")
            ?: return false
        return flat.contains(packageName)
    }

    private fun batteryUnrestricted(): Boolean {
        val pm = getSystemService(Context.POWER_SERVICE) as? PowerManager ?: return true
        return pm.isIgnoringBatteryOptimizations(packageName)
    }

    private fun postNotifGranted(): Boolean {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED
        } else {
            true
        }
    }

    private fun refresh() {
        val notifOk = listenerEnabled()
        val battOk = batteryUnrestricted()
        val postOk = postNotifGranted()
        val paused = PrexpeNotificationService.isPaused(this)
        val prov = Store.get(this, "provider", "prexpe").uppercase()

        when {
            paused -> {
                statusPill.text = "PAUSADO"
                statusPill.setTextColor(Color.parseColor("#9A9A9A"))
                statusPill.background = boxBg(Color.parseColor("#141414"), Color.parseColor("#333333"), 99)
            }
            notifOk -> {
                statusPill.text = "ACTIVO • $prov"
                statusPill.setTextColor(Color.BLACK)
                statusPill.background = boxBg(Color.WHITE, Color.WHITE, 99)
            }
            else -> {
                statusPill.text = "FALTA PERMISO"
                statusPill.setTextColor(Color.parseColor("#F59E0B"))
                statusPill.background = boxBg(Color.parseColor("#1F1605"), Color.parseColor("#F59E0B"), 99)
            }
        }

        // Actualizar checks de Permisos
        setPermBadge(permNotifBadge, notifOk)
        setPermBadge(permBatteryBadge, battOk)
        setPermBadge(permPostBadge, postOk)
        permPostBtn.visibility = if (postOk || Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) View.GONE else View.VISIBLE

        val allOk = notifOk && battOk && postOk
        if (allOk) {
            permSummaryBanner.text = "✓ Todos los permisos activos — Listo 24/7"
            permSummaryBanner.setTextColor(Color.BLACK)
            permSummaryBanner.background = boxBg(Color.WHITE, Color.WHITE, 12)
        } else {
            val missing = listOf(notifOk, battOk, postOk).count { !it }
            permSummaryBanner.text = "Faltan $missing permiso(s) por activar (haz clic uno por uno)"
            permSummaryBanner.setTextColor(Color.parseColor("#F59E0B"))
            permSummaryBanner.background = boxBg(Color.parseColor("#1F1605"), Color.parseColor("#F59E0B"), 12)
        }

        toggleServiceBtn.text = if (paused) "Reanudar servicio en 2do plano" else "Detener servicio (modo ahorro)"
        toggleServiceBtn.setTextColor(if (paused) Color.BLACK else Color.WHITE)
        toggleServiceBtn.background = boxBg(
            Color.parseColor(if (paused) "#FFFFFF" else "#1F1010"),
            Color.parseColor(if (paused) "#FFFFFF" else "#7F1D1D"),
            10
        )

        val modeLabel = if (paused) "Detenido" else "2do plano (0% reposo)"
        queueView.text = "$modeLabel • Solo leyendo: $prov • Cola: ${Store.queueSize(this)}"
        logView.text = Store.get(this, "log").ifBlank { "Sin notificaciones de pago todavía." }
        seenView.text = Store.get(this, "seen").ifBlank { "Aún no ha llegado ninguna alerta de $prov." }
    }

    private fun testConnection() {
        saveConfig()
        val ctx = applicationContext
        val prov = Store.get(ctx, "provider", "prexpe")
        val body = JSONObject()
            .put("provider", prov)
            .put("package", "test")
            .put("title", prov.replaceFirstChar { it.uppercase() })
            .put("text", "Recibiste S/ 1.00 de PRUEBA")
            .put("dry_run", true)
            .toString()
        Thread {
            val r = Sender.post(ctx, body)
            val msg = if (r.delivered) {
                "Conexión OK: Token Móvil aceptado"
            } else {
                "Falló: ${r.message}"
            }
            Store.log(ctx, "Prueba: $msg")
            runOnUiThread {
                refresh()
                toast(msg)
            }
        }.start()
    }

    private fun toast(msg: String) = Toast.makeText(this, msg, Toast.LENGTH_LONG).show()
}
