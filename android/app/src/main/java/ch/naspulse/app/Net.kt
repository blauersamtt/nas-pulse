// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 zerokool
package ch.naspulse.app

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.IOException
import java.net.ConnectException
import java.net.HttpURLConnection
import java.net.MalformedURLException
import java.net.NoRouteToHostException
import java.net.SocketTimeoutException
import java.net.URI
import java.net.URL
import java.net.UnknownHostException

class NetError(msg: String) : IOException(msg)

/** Antwort von /api/discover: Wer ist der Server, und unter welchen Adressen ist er sonst erreichbar? */
data class ServerInfo(
    val name: String,
    val port: Int,
    val lan: List<String>,
    val tailscale: List<String>,
    val knowsAddresses: Boolean,
    val outdated: Boolean,
)

enum class Route(val label: String, val long: String) {
    LOCAL("Lokal", "Zuhause im WLAN"),
    TAILSCALE("Tailscale", "Unterwegs über Tailscale"),
}

object Net {
    const val DEFAULT_PORT = 8765

    /** "192.168.1.5" → "http://192.168.1.5:8765", leer bleibt leer. */
    fun normalize(input: String, port: Int = DEFAULT_PORT): String {
        var s = input.trim().trimEnd('/')
        if (s.isEmpty()) return ""
        if (!s.startsWith("http://", true) && !s.startsWith("https://", true)) s = "http://$s"
        return try {
            val u = URI(s)
            val host = u.host ?: return s
            val h = if (host.contains(':') && !host.startsWith("[")) "[$host]" else host
            val p = when {
                u.port > 0 -> u.port
                u.scheme.equals("https", true) -> -1
                else -> port
            }
            "${u.scheme.lowercase()}://$h" + if (p > 0) ":$p" else ""
        } catch (e: Exception) {
            s
        }
    }

    fun display(base: String) = base.removePrefix("http://")

    fun portOf(base: String): Int = try { URI(base).port } catch (e: Exception) { -1 }

    fun looksLikeHost(s: String): Boolean {
        val t = s.trim()
        return t.length >= 4 && !t.contains(' ') && (t.contains('.') || t.contains(':'))
    }

    private fun open(url: String, timeoutMs: Int) = (URL(url).openConnection() as HttpURLConnection).apply {
        connectTimeout = timeoutMs
        readTimeout = timeoutMs
        instanceFollowRedirects = false
        useCaches = false
        setRequestProperty("Accept", "application/json")
    }

    private fun healthSync(base: String, timeoutMs: Int): Boolean = try {
        val c = open("$base/api/health", timeoutMs)
        try {
            c.responseCode == 200 && c.inputStream.bufferedReader().readText().contains("\"ok\"")
        } finally {
            c.disconnect()
        }
    } catch (e: Exception) {
        false
    }

    suspend fun health(base: String, timeoutMs: Int): Boolean = withContext(Dispatchers.IO) {
        base.isNotEmpty() && healthSync(base, timeoutMs)
    }

    suspend fun discover(base: String, timeoutMs: Int = 3500): ServerInfo = withContext(Dispatchers.IO) {
        val c = open("$base/api/discover", timeoutMs)
        try {
            when (c.responseCode) {
                200 -> {
                    val j = JSONObject(c.inputStream.bufferedReader().readText())
                    if (j.optString("app") != "nas-pulse") throw NetError("Unter dieser Adresse läuft kein NAS Pulse")
                    val a = j.optJSONObject("addresses")
                    fun list(k: String): List<String> {
                        val arr = a?.optJSONArray(k) ?: return emptyList()
                        return List(arr.length()) { arr.optString(it) }.filter { it.isNotBlank() }
                    }
                    ServerInfo(j.optString("name", "NAS"), j.optInt("port", DEFAULT_PORT), list("lan"), list("tailscale"), a != null, false)
                }
                404 -> {
                    // Ältere NAS-Pulse-Version ohne /api/discover: Verbindung geht, Auto-Ausfüllen nicht
                    if (!healthSync(base, timeoutMs)) throw NetError("Unter dieser Adresse läuft kein NAS Pulse")
                    ServerInfo("NAS", portOf(base), emptyList(), emptyList(), false, true)
                }
                else -> throw NetError("Unerwartete Antwort (${c.responseCode}) – ist das NAS Pulse?")
            }
        } finally {
            c.disconnect()
        }
    }

    /** Meldet sich an und gibt den Sitzungs-Token (Cookie np_session) zurück. */
    suspend fun login(base: String, password: String): String = withContext(Dispatchers.IO) {
        val c = open("$base/api/login", 8000)
        try {
            c.requestMethod = "POST"
            c.doOutput = true
            c.setRequestProperty("Content-Type", "application/json")
            c.outputStream.use { it.write(JSONObject().put("password", password).toString().toByteArray()) }
            when (c.responseCode) {
                200 -> Unit
                401 -> throw NetError("Falsches Passwort")
                429 -> throw NetError("Zu viele Fehlversuche – bitte 10 Minuten warten")
                else -> throw NetError("Anmeldung fehlgeschlagen (${c.responseCode})")
            }
            c.headerFields.entries
                .filter { it.key?.equals("Set-Cookie", true) == true }
                .flatMap { it.value }
                .firstNotNullOfOrNull { Regex("np_session=([^;]+)").find(it)?.groupValues?.get(1) }
                ?: throw NetError("Der Server hat keine Anmeldung geliefert")
        } finally {
            c.disconnect()
        }
    }

    fun friendly(e: Throwable, tailscale: Boolean = false): String = when (e) {
        is NetError -> e.message ?: "Fehler"
        is SocketTimeoutException, is ConnectException, is NoRouteToHostException ->
            if (tailscale) "Nicht erreichbar – ist Tailscale auf dem Handy verbunden?"
            else "Nicht erreichbar – ist das Handy im selben WLAN?"
        is UnknownHostException -> "Name nicht gefunden – trag lieber die IP-Adresse ein"
        is MalformedURLException, is IllegalArgumentException -> "Ungültige Adresse"
        else -> e.message ?: e.javaClass.simpleName
    }

    /** Zuhause zuerst (schnell), sonst Tailscale. */
    suspend fun pickRoute(local: String, ts: String): Route? {
        if (local.isNotEmpty() && health(local, 1500)) return Route.LOCAL
        if (ts.isNotEmpty() && health(ts, 4000)) return Route.TAILSCALE
        if (local.isNotEmpty() && health(local, 3000)) return Route.LOCAL
        return null
    }
}
