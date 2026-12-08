package pe.verificador.prexpesync

import android.content.Context
import java.net.HttpURLConnection
import java.net.URL

/** Envía notificaciones al panel usando el Token Móvil dedicado (X-MOBILE-TOKEN). */
object Sender {
    const val PATH = "/api/integrations/push-notification"

    data class Result(val delivered: Boolean, val permanent: Boolean, val message: String)

    fun post(c: Context, body: String): Result {
        val base = Store.get(c, "url").trim().trimEnd('/')
        val token = Store.get(c, "mobile_token").trim()
        if (base.isEmpty() || token.isEmpty()) {
            return Result(false, false, "Falta configurar URL del panel o Token Móvil")
        }
        if (!base.startsWith("https://")) {
            return Result(false, true, "La URL del panel debe empezar con https://")
        }

        return try {
            val conn = URL(base + PATH).openConnection() as HttpURLConnection
            conn.requestMethod = "POST"
            conn.connectTimeout = 5_000
            conn.readTimeout = 8_000
            conn.useCaches = false
            conn.doOutput = true
            conn.setRequestProperty("Connection", "close")
            conn.setRequestProperty("Content-Type", "application/json")
            conn.setRequestProperty("X-MOBILE-TOKEN", token)
            conn.outputStream.use { it.write(body.toByteArray(Charsets.UTF_8)) }

            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else conn.errorStream
            val text = stream?.bufferedReader()?.use { it.readText() } ?: ""
            conn.disconnect()

            when {
                code in 200..299 -> Result(true, false, text)
                code == 401 || code == 408 || code == 429 || code >= 500 ->
                    Result(false, false, "HTTP $code ${text.take(120)}")
                else -> Result(false, true, "HTTP $code ${text.take(120)}")
            }
        } catch (e: Exception) {
            Result(false, false, "Sin conexión (${e.javaClass.simpleName})")
        }
    }
}
