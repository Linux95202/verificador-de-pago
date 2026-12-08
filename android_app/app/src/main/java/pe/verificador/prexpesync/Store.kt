package pe.verificador.prexpesync

import android.content.Context
import org.json.JSONArray
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** Almacenamiento local simple: configuración, bitácora, cola de reintentos y anti-duplicados. */
object Store {
    private const val FILE = "prexpe_sync"
    private const val MAX_LOG = 40
    private const val MAX_QUEUE = 300
    private const val DEDUP_WINDOW_MS = 5 * 60 * 1000L

    private val recent = HashMap<String, Long>()

    private fun prefs(c: Context) = c.getSharedPreferences(FILE, Context.MODE_PRIVATE)

    fun get(c: Context, key: String, default: String = ""): String =
        prefs(c).getString(key, default) ?: default

    fun put(c: Context, key: String, value: String) {
        prefs(c).edit().putString(key, value).apply()
    }

    @Synchronized
    fun log(c: Context, line: String) {
        val stamp = SimpleDateFormat("dd/MM HH:mm:ss", Locale.US).format(Date())
        val lines = get(c, "log").split("\n").filter { it.isNotBlank() }.toMutableList()
        lines.add(0, "[$stamp] $line")
        put(c, "log", lines.take(MAX_LOG).joinToString("\n"))
    }

    @Synchronized
    fun rememberSeen(c: Context, entry: String) {
        val list = get(c, "seen").split("\n").filter { it.isNotBlank() }.toMutableList()
        list.remove(entry)
        list.add(0, entry)
        put(c, "seen", list.take(12).joinToString("\n"))
    }

    @Synchronized
    fun enqueue(c: Context, payload: String) {
        val arr = JSONArray(get(c, "queue", "[]"))
        val out = JSONArray()
        val start = maxOf(0, arr.length() - (MAX_QUEUE - 1))
        for (i in start until arr.length()) out.put(arr.getString(i))
        out.put(payload)
        put(c, "queue", out.toString())
    }

    @Synchronized
    fun takeQueue(c: Context): List<String> {
        val arr = JSONArray(get(c, "queue", "[]"))
        put(c, "queue", "[]")
        return List(arr.length()) { arr.getString(it) }
    }

    fun queueSize(c: Context): Int = JSONArray(get(c, "queue", "[]")).length()

    /** true si la misma notificación ya se procesó en los últimos 5 minutos. */
    @Synchronized
    fun isDuplicate(key: String, now: Long): Boolean {
        recent.entries.removeAll { now - it.value > DEDUP_WINDOW_MS }
        if (recent.containsKey(key)) return true
        recent[key] = now
        return false
    }
}
