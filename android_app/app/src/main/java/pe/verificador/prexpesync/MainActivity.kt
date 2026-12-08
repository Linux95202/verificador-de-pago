package pe.verificador.prexpesync

import android.app.Activity
import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.AdapterView
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.EditText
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
    private lateinit var filterInput: EditText
    private lateinit var statusPill: TextView
    private lateinit var queueView: TextView
    private lateinit var logView: TextView
    private lateinit var seenView: TextView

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
            setPadding(0, dp(6), 0, dp(4))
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
            setPadding(dp(16), dp(24), dp(16), dp(28))
            setBackgroundColor(Color.BLACK)
        }

        // Encabezado
        root.addView(label("Prexpe Sync", 25f, "#FFFFFF", bold = true))
        root.addView(label("Lector automático de pagos (Fecha, Hora y Monto).", 13f, "#8A8A8A"))

        // Barra de 3 Pestañas
        val tabBar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply {
                topMargin = dp(10)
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

        // --- PESTAÑA 1: INICIO (Estado + Notificaciones leídas) ---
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
            addView(label("Últimas Notificaciones Vistas", 14f, "#FFFFFF", bold = true))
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
            filterInput = field("Opcional (auto según medio elegido)", Store.get(this@MainActivity, "filter", ""))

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
            addView(label("Filtro personalizado (dejar vacío para automático)"))
            addView(filterInput)

            addView(btn("Guardar y Probar Conexión", primary = true) { testConnection() })
        })
        root.addView(panelConexion)

        // --- PESTAÑA 3: PERMISOS ---
        panelPermisos = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        panelPermisos.addView(card {
            addView(label("Permisos 24/7 en Segundo Plano", 15f, "#FFFFFF", bold = true))
            addView(label("Activa ambos permisos una sola vez para que Android no cierre el servicio.", 12f, "#8A8A8A"))
            addView(btn("1. Activar acceso a notificaciones", primary = true) {
                startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))
            })
            addView(btn("2. Quitar restricción de batería", primary = false) {
                startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
            })
            addView(btn("Reintentar envíos pendientes", primary = false) {
                Thread { PrexpeNotificationService.flushQueue(applicationContext) }.start()
                toast("Revisando cola...")
            })
            addView(label("Tip Xiaomi/Redmi/Oppo: activa 'Inicio automático' (Autostart) en Ajustes de la app.", 11f, "#737373"))
        })
        root.addView(panelPermisos)

        selectTab(0)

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
        val pos = providerSpinner.selectedItemPosition.coerceIn(0, providerKeys.lastIndex)
        Store.put(this, "provider", providerKeys[pos])
        Store.put(this, "url", urlInput.text.toString().trim())
        Store.put(this, "mobile_token", tokenInput.text.toString().trim())
        Store.put(this, "filter", filterInput.text.toString().trim())
    }

    private fun listenerEnabled(): Boolean {
        val flat = Settings.Secure.getString(contentResolver, "enabled_notification_listeners")
            ?: return false
        return flat.contains(packageName)
    }

    private fun refresh() {
        val active = listenerEnabled()
        val prov = Store.get(this, "provider", "prexpe").uppercase()
        statusPill.text = if (active) "ACTIVO • $prov" else "FALTA PERMISO"
        statusPill.setTextColor(Color.parseColor(if (active) "#000000" else "#F59E0B"))
        statusPill.background = boxBg(
            Color.parseColor(if (active) "#FFFFFF" else "#1F1605"),
            Color.parseColor(if (active) "#FFFFFF" else "#F59E0B"),
            99
        )
        queueView.text = "Solo leyendo: $prov  •  Cola: ${Store.queueSize(this)}  •  0% CPU en reposo"
        logView.text = Store.get(this, "log").ifBlank { "Sin notificaciones de pago todavía." }
        seenView.text = Store.get(this, "seen").ifBlank { "Aún no se ha visto ninguna notificación." }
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
