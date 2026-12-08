package pe.verificador.prexpesync

import android.content.Context
import java.net.HttpURLConnection
import java.net.URL
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/** Envía al panel con firma HMAC-SHA256 (mismo esquema que la API estilo Binance del panel). */
object Sender {
    const val PATH = "/api/integrations/push-notification"

    data class Result(val delivered: Boolean, val permanent: Boolean, val message: String)

    private fun hmacHex(secret: String, message: String): String {
        val mac = Mac.getInstance("HmacSHA256")
        mac.init(SecretKeySpec(secret.toByteArray(Charsets.UTF_8), "HmacSHA256"))
        return mac.doFinal(message.toByteArray(Charsets.UTF_8)).joinToString("") { "%02x".format(it) }
    }

    fun post(c: Context, body: String): Result {
        val base = Store.get(c, "url").trim().trimEnd('/')
        val key = Store.get(c, "key").trim()
        val secret = Store.get(c, "secret").trim()
        if (base.isEmpty() || key.isEmpty() || secret.isEmpty()) {
            return Result(false, false, "Falta configurar URL, API Key o API Secret")
        }
        if (!base.startsWith("https://")) {
            return Result(false, true, "La URL del panel debe empezar con https://")
        }

        val timestamp = System.currentTimeMillis().toString()
        val signature = hmacHex(secret, timestamp + "POST" + PATH + body)

        return try {
            val conn = URL(base + PATH).openConnection() as HttpURLConnection
            conn.requestMethod = "POST"
            conn.connectTimeout = 10_000
            conn.readTimeout = 15_000
            conn.doOutput = true
            conn.setRequestProperty("Content-Type", "application/json")
            conn.setRequestProperty("X-API-KEY", key)
            conn.setRequestProperty("X-TIMESTAMP", timestamp)
            conn.setRequestProperty("X-SIGNATURE", signature)
            conn.outputStream.use { it.write(body.toByteArray(Charsets.UTF_8)) }

            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else conn.errorStream
            val text = stream?.bufferedReader()?.use { it.readText() } ?: ""
            conn.disconnect()

            when {
                code in 200..299 -> Result(true, false, text)
                // Errores recuperables: se deja en cola y se reintenta
                code == 401 || code == 408 || code == 429 || code >= 500 ->
                    Result(false, false, "HTTP $code ${text.take(120)}")
                // Errores definitivos: no tiene sentido reintentar
                else -> Result(false, true, "HTTP $code ${text.take(120)}")
            }
        } catch (e: Exception) {
            Result(false, false, "Sin conexión (${e.javaClass.simpleName})")
        }
    }
}
