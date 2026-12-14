// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 zerokool
package ch.naspulse.app

import android.annotation.SuppressLint
import android.app.Activity
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.net.ConnectivityManager
import android.net.Network
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.view.View
import android.webkit.JavascriptInterface
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.VpnLock
import androidx.compose.material.icons.rounded.Wifi
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.view.WindowCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

enum class Phase { SEARCHING, WEB, OFFLINE }

/** Für die Weboberfläche: window.NPApp.route(), .openConnection(), .theme(bg, dark). */
class Bridge(private val ctl: Controller) {
    @JavascriptInterface
    fun route(): String = ctl.routeLabel

    @JavascriptInterface
    fun openConnection() = ctl.post { ctl.openSheet() }

    @JavascriptInterface
    fun theme(bg: String, dark: Boolean) = ctl.post { ctl.setPageTheme(bg, dark) }
}

class Controller(private val ctx: Context, val prefs: Prefs, private val scope: CoroutineScope) {
    var phase by mutableStateOf(Phase.SEARCHING)
        private set
    var route by mutableStateOf<Route?>(null)
        private set
    var pageBg by mutableStateOf<Color?>(null)
        private set
    var pageDark by mutableStateOf<Boolean?>(null)
        private set
    var sheet by mutableStateOf(false)
    var localOk by mutableStateOf<Boolean?>(null)
        private set
    var tsOk by mutableStateOf<Boolean?>(null)
        private set

    @Volatile
    var routeLabel: String = ""
        private set

    private val main = Handler(Looper.getMainLooper())
    private var job: Job? = null
    val web: WebView = buildWebView()

    fun post(r: () -> Unit) {
        main.post(r)
    }

    fun openSheet() {
        sheet = true
        probe()
    }

    fun setPageTheme(bg: String, dark: Boolean) {
        pageDark = dark
        try {
            pageBg = Color(android.graphics.Color.parseColor(bg.trim()))
        } catch (e: IllegalArgumentException) {
            // unbekanntes Farbformat: Standardfarbe behalten
        }
    }

    fun base(r: Route) = if (r == Route.LOCAL) prefs.local else prefs.tailscale

    fun isOwn(url: String): Boolean {
        val u = Uri.parse(url)
        return listOf(prefs.local, prefs.tailscale).any { b ->
            b.isNotEmpty() && Uri.parse(b).let { it.scheme == u.scheme && it.host == u.host && it.port == u.port }
        }
    }

    /** Route wählen (zuhause zuerst) und die Oberfläche bei einem Wechsel auf der gleichen Seite neu laden. */
    fun connect(showSearch: Boolean) {
        job?.cancel()
        job = scope.launch {
            if (showSearch) phase = Phase.SEARCHING
            val r = Net.pickRoute(prefs.local, prefs.tailscale)
            if (r == null) {
                if (phase != Phase.WEB) phase = Phase.OFFLINE
                return@launch
            }
            val changed = r != route || web.url.isNullOrEmpty() || web.url == "about:blank" || phase == Phase.OFFLINE
            route = r
            routeLabel = r.label
            if (changed) {
                val frag = web.url?.let { Uri.parse(it).fragment }.orEmpty()
                web.loadUrl(base(r) + "/" + if (frag.isNotEmpty()) "#$frag" else "")
            } else {
                web.evaluateJavascript("window.__npChip&&window.__npChip()", null)
            }
            phase = Phase.WEB
        }
    }

    fun networkChanged() = post {
        scope.launch {
            delay(1500)
            connect(false)
        }
    }

    fun probe() {
        scope.launch {
            localOk = null
            tsOk = null
            val a = async { Net.health(prefs.local, 2500) }
            val b = async { Net.health(prefs.tailscale, 4000) }
            localOk = a.await()
            tsOk = b.await()
        }
    }

    fun logout() {
        Session.clear()
        web.loadUrl("about:blank")
        web.clearHistory()
    }

    fun destroy() {
        job?.cancel()
        web.destroy()
    }

    private fun pageFinished(view: WebView, url: String?) {
        if (url == null || !isOwn(url)) return
        view.evaluateJavascript(INJECT, null)
        // Anmeldung auf die andere Adresse übertragen, damit ein Wechsel WLAN ↔ Tailscale ohne neues Login klappt
        val r = route ?: return
        val other = base(if (r == Route.LOCAL) Route.TAILSCALE else Route.LOCAL)
        val tok = Session.token(base(r)) ?: return
        if (other.isNotEmpty() && Session.token(other) != tok) Session.store(tok, other)
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun buildWebView() = WebView(ctx).apply {
        settings.javaScriptEnabled = true
        settings.domStorageEnabled = true
        settings.allowFileAccess = false
        settings.allowContentAccess = false
        settings.setSupportZoom(false)
        settings.mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
        setBackgroundColor(android.graphics.Color.TRANSPARENT)
        overScrollMode = View.OVER_SCROLL_NEVER
        addJavascriptInterface(Bridge(this@Controller), "NPApp")
        webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                if (isOwn(request.url.toString())) return false
                // Fremde Links (z. B. Hilfeseiten) im normalen Browser öffnen, nie in der App
                runCatching { ctx.startActivity(Intent(Intent.ACTION_VIEW, request.url).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
                return true
            }

            override fun onPageStarted(view: WebView, url: String?, favicon: Bitmap?) = Unit

            override fun onPageFinished(view: WebView, url: String?) = pageFinished(view, url)

            override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
                if (request.isForMainFrame) {
                    route = null
                    phase = Phase.OFFLINE
                }
            }
        }
    }

    companion object {
        /** Zeigt in der Weboberfläche neben „live" die aktuelle Route und meldet die Seitenfarbe für die Statusleiste. */
        private const val INJECT = """
(function(){
  if (!window.NPApp) return;
  var root = document.documentElement;
  function theme(){ try { var bg = getComputedStyle(root).getPropertyValue('--bg').trim(); if (bg) NPApp.theme(bg, root.dataset.theme === 'dark'); } catch (e) {} }
  function chip(){
    // Route als Zusatz in der vorhandenen „live"-Pille; antippen öffnet die Verbindungsansicht der App
    var c = document.getElementById('conn'); if (!c) return;
    var r = document.getElementById('np-route');
    if (!r) {
      r = document.createElement('b'); r.id = 'np-route';
      c.appendChild(r);
      c.setAttribute('role', 'button');
      c.setAttribute('aria-label', 'Verbindung der App anzeigen');
      c.addEventListener('click', function(){ NPApp.openConnection(); });
    }
    r.textContent = NPApp.route();
  }
  window.__npChip = chip;
  if (!window.__npInit) {
    window.__npInit = 1;
    var st = document.createElement('style');
    st.textContent = '#conn{cursor:pointer}#np-route{font-weight:600;color:var(--text)}'
      + '#np-route::before{content:"·";margin-right:7px;color:var(--muted);font-weight:400}';
    document.head.appendChild(st);
    new MutationObserver(theme).observe(root, {attributes: true, attributeFilter: ['data-theme', 'data-palette']});
  }
  theme(); chip(); setTimeout(function(){ theme(); chip(); }, 800);
})();
"""
    }
}

class ActivityHooks {
    var onResume: (() -> Unit)? = null
    var onPause: (() -> Unit)? = null
}

@Composable
fun MainScreen(prefs: Prefs, hooks: ActivityHooks, onEdit: () -> Unit, onLoggedOut: () -> Unit) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val ctl = remember { Controller(ctx, prefs, scope) }
    val p = LocalPal.current
    val sysDark = isSystemInDarkTheme()

    DisposableEffect(Unit) {
        val cm = ctx.getSystemService(ConnectivityManager::class.java)
        val cb = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) = ctl.networkChanged()
            override fun onLost(network: Network) = ctl.networkChanged()
        }
        cm.registerDefaultNetworkCallback(cb)
        hooks.onResume = {
            ctl.web.onResume()
            ctl.web.resumeTimers()
            if (ctl.phase == Phase.WEB) ctl.connect(false)
        }
        hooks.onPause = {
            ctl.web.onPause()
            ctl.web.pauseTimers()
        }
        ctl.connect(true)
        onDispose {
            runCatching { cm.unregisterNetworkCallback(cb) }
            hooks.onResume = null
            hooks.onPause = null
            ctl.destroy()
        }
    }

    // Nicht erreichbar: alle paar Sekunden still neu versuchen
    LaunchedEffect(ctl.phase) {
        if (ctl.phase == Phase.OFFLINE) {
            ctl.probe()
            while (true) {
                delay(8000)
                ctl.connect(false)
            }
        }
    }

    BackHandler(enabled = ctl.phase == Phase.WEB) {
        if (ctl.web.canGoBack()) ctl.web.goBack() else (ctx as Activity).moveTaskToBack(true)
    }

    val darkBars = if (ctl.phase == Phase.WEB) ctl.pageDark ?: sysDark else sysDark
    val view = LocalView.current
    SideEffect {
        val w = (view.context as Activity).window
        WindowCompat.getInsetsController(w, view).apply {
            isAppearanceLightStatusBars = !darkBars
            isAppearanceLightNavigationBars = !darkBars
        }
    }

    Box(Modifier.fillMaxSize().background(if (ctl.phase == Phase.WEB) ctl.pageBg ?: p.bg else p.bg)) {
        AndroidView(factory = { ctl.web }, modifier = Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing))
        when (ctl.phase) {
            Phase.SEARCHING -> Searching(prefs.name)
            Phase.OFFLINE -> Offline(ctl, onEdit)
            Phase.WEB -> Unit
        }
        if (ctl.sheet) {
            ConnectionSheet(
                ctl,
                onEdit = { ctl.sheet = false; onEdit() },
                onLogout = { ctl.sheet = false; ctl.logout(); onLoggedOut() },
            )
        }
    }
}

@Composable
private fun Searching(name: String) {
    val p = LocalPal.current
    Column(
        Modifier.fillMaxSize().background(p.bg).windowInsetsPadding(WindowInsets.safeDrawing).padding(32.dp),
        verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Logo(64.dp)
        Spacer(Modifier.height(22.dp))
        Text("Verbinde mit ${name.ifBlank { "NAS Pulse" }}…", color = p.text, fontSize = 18.sp, fontWeight = FontWeight.SemiBold)
        Spacer(Modifier.height(6.dp))
        Text("Zuhause wird zuerst geprüft, sonst Tailscale.", color = p.muted, fontSize = 13.5.sp)
        Spacer(Modifier.height(22.dp))
        LinearProgressIndicator(
            modifier = Modifier.width(140.dp).height(4.dp).clip(RoundedCornerShape(50)),
            color = p.text, trackColor = p.well,
        )
    }
}

@Composable
private fun Offline(ctl: Controller, onEdit: () -> Unit) {
    val p = LocalPal.current
    Column(
        Modifier.fillMaxSize().background(p.bg).windowInsetsPadding(WindowInsets.safeDrawing)
            .verticalScroll(rememberScrollState()).padding(20.dp),
        verticalArrangement = Arrangement.Center,
    ) {
        Logo()
        Spacer(Modifier.height(20.dp))
        Text("Server nicht erreichbar", color = p.text, fontSize = 28.sp, fontWeight = FontWeight.SemiBold, letterSpacing = (-0.5).sp)
        Spacer(Modifier.height(8.dp))
        Text("Weder zuhause noch über Tailscale. Die App versucht es alle paar Sekunden erneut.", color = p.muted, fontSize = 15.sp, lineHeight = 21.sp)
        Spacer(Modifier.height(22.dp))
        RouteList(ctl)
        Spacer(Modifier.height(22.dp))
        PillButton("Erneut versuchen", { ctl.connect(true) }, Modifier.fillMaxWidth())
        Spacer(Modifier.height(10.dp))
        PillButton("Adressen ändern", onEdit, Modifier.fillMaxWidth(), primary = false)
    }
}

@Composable
private fun RouteList(ctl: Controller) {
    val p = LocalPal.current
    Section {
        RouteRow(Icons.Rounded.Wifi, "Zuhause", ctl.prefs.local, ctl.localOk, ctl.phase == Phase.WEB && ctl.route == Route.LOCAL)
        HorizontalDivider(color = p.line)
        RouteRow(Icons.Rounded.VpnLock, "Unterwegs · Tailscale", ctl.prefs.tailscale, ctl.tsOk, ctl.phase == Phase.WEB && ctl.route == Route.TAILSCALE)
    }
}

@Composable
private fun RouteRow(icon: ImageVector, title: String, base: String, ok: Boolean?, active: Boolean) {
    val p = LocalPal.current
    Row(Modifier.fillMaxWidth().padding(16.dp), verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.size(38.dp).clip(RoundedCornerShape(12.dp)).background(p.well), contentAlignment = Alignment.Center) {
            Icon(icon, null, tint = p.text, modifier = Modifier.size(20.dp))
        }
        Spacer(Modifier.width(12.dp))
        Column(Modifier.weight(1f)) {
            Text(title, color = p.text, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
            Text(if (base.isEmpty()) "nicht eingetragen" else Net.display(base), color = p.muted, fontSize = 12.5.sp)
        }
        Spacer(Modifier.width(8.dp))
        when {
            base.isEmpty() -> Pill(Tone.NEUTRAL, "–")
            ok == null -> Pill(Tone.NEUTRAL, "prüfe", busy = true)
            ok && active -> Pill(Tone.OK, "aktiv")
            ok -> Pill(Tone.OK, "erreichbar")
            else -> Pill(Tone.BAD, "nicht erreichbar")
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ConnectionSheet(ctl: Controller, onEdit: () -> Unit, onLogout: () -> Unit) {
    val p = LocalPal.current
    val state = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    ModalBottomSheet(onDismissRequest = { ctl.sheet = false }, sheetState = state, containerColor = p.bg) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp).navigationBarsPadding().padding(bottom = 16.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Logo(44.dp)
                Spacer(Modifier.width(12.dp))
                Column {
                    Text("Verbindung", color = p.text, fontSize = 20.sp, fontWeight = FontWeight.SemiBold)
                    Text(ctl.prefs.name.ifBlank { "NAS Pulse" }, color = p.muted, fontSize = 13.sp)
                }
            }
            Spacer(Modifier.height(18.dp))
            // Große Statuskarte, angelehnt an die Verbindungskarte von NordVPN (Mobbin)
            val r = ctl.route
            Column(
                Modifier.fillMaxWidth().clip(RoundedCornerShape(24.dp)).background(if (r != null) p.upSoft else p.downSoft).padding(18.dp),
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Box(Modifier.size(9.dp).clip(CircleShape).background(if (r != null) p.up else p.down))
                    Spacer(Modifier.width(8.dp))
                    Text(if (r != null) "Verbunden" else "Getrennt", color = if (r != null) p.up else p.down, fontSize = 13.sp, fontWeight = FontWeight.Bold)
                }
                Spacer(Modifier.height(6.dp))
                Text(r?.long ?: "Kein Weg zum Server", color = p.text, fontSize = 22.sp, fontWeight = FontWeight.SemiBold)
                if (r != null) Text(Net.display(ctl.base(r)), color = p.muted, fontSize = 13.sp)
            }
            Spacer(Modifier.height(16.dp))
            RouteList(ctl)
            Spacer(Modifier.height(18.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                PillButton("Neu verbinden", { ctl.sheet = false; ctl.connect(true) }, Modifier.weight(1f), primary = false)
                PillButton("Adressen ändern", onEdit, Modifier.weight(1f))
            }
            Spacer(Modifier.height(6.dp))
            TextButton(onClick = onLogout, modifier = Modifier.fillMaxWidth()) {
                Text("Abmelden", color = p.down, fontWeight = FontWeight.SemiBold, textAlign = TextAlign.Center)
            }
        }
    }
}
