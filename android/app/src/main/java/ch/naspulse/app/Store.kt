// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 zerokool
package ch.naspulse.app

import android.content.Context
import android.webkit.CookieManager
import androidx.core.content.edit

/** Nur Adressen und Servername – das Passwort wird nie gespeichert. */
class Prefs(ctx: Context) {
    private val p = ctx.getSharedPreferences("naspulse", Context.MODE_PRIVATE)

    var local: String
        get() = p.getString("local", "") ?: ""
        set(v) = p.edit { putString("local", v) }
    var tailscale: String
        get() = p.getString("tailscale", "") ?: ""
        set(v) = p.edit { putString("tailscale", v) }
    var name: String
        get() = p.getString("name", "") ?: ""
        set(v) = p.edit { putString("name", v) }

    val configured get() = local.isNotEmpty() || tailscale.isNotEmpty()
}

/** Die Anmeldung (Cookie np_session) gilt für beide Adressen, damit man sich nur einmal anmeldet. */
object Session {
    private const val NAME = "np_session"

    fun token(vararg bases: String): String? {
        val cm = CookieManager.getInstance()
        for (b in bases) {
            if (b.isEmpty()) continue
            val v = cm.getCookie(b)?.split(';')?.map { it.trim() }
                ?.firstOrNull { it.startsWith("$NAME=") }?.substringAfter('=')
            if (!v.isNullOrEmpty()) return v
        }
        return null
    }

    fun store(token: String, vararg bases: String) {
        val cm = CookieManager.getInstance()
        cm.setAcceptCookie(true)
        bases.filter { it.isNotEmpty() }.forEach {
            cm.setCookie(it, "$NAME=$token; Path=/; Max-Age=2592000; HttpOnly; SameSite=Strict")
        }
        cm.flush()
    }

    fun clear() {
        CookieManager.getInstance().removeAllCookies(null)
        CookieManager.getInstance().flush()
    }
}
