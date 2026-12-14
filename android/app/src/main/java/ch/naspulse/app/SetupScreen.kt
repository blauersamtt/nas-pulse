// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 zerokool
package ch.naspulse.app

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Visibility
import androidx.compose.material.icons.rounded.VisibilityOff
import androidx.compose.material.icons.rounded.VpnLock
import androidx.compose.material.icons.rounded.Wifi
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

sealed interface Check {
    data object Idle : Check
    data object Busy : Check
    data class Found(val name: String, val note: String?) : Check
    data class Failed(val msg: String) : Check
}

/** Ein Adressfeld. auto = vom Server übernommen (darf überschrieben werden, solange der Nutzer nichts tippt). */
class Addr(initial: String) {
    var text by mutableStateOf(initial)
    var auto by mutableStateOf(false)
    var state by mutableStateOf<Check>(Check.Idle)
}

@Composable
fun SetupScreen(prefs: Prefs, canCancel: Boolean, onDone: () -> Unit, onCancel: () -> Unit) {
    val p = LocalPal.current
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val local = remember { Addr(Net.display(prefs.local)) }
    val ts = remember { Addr(Net.display(prefs.tailscale)) }
    var pw by remember { mutableStateOf("") }
    var showPw by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    var name by remember { mutableStateOf(prefs.name) }
    var tsHint by remember { mutableStateOf<String?>(null) }
    val session = remember { Session.token(prefs.local, prefs.tailscale) }

    BackHandler(enabled = canCancel) { onCancel() }

    // Adresse prüfen und – wenn das andere Feld leer oder automatisch ist – die Gegenadresse vom Server übernehmen
    suspend fun check(me: Addr, other: Addr, meIsLocal: Boolean) {
        val base = Net.normalize(me.text)
        if (base.isEmpty()) {
            me.state = Check.Idle
            if (meIsLocal) tsHint = null
            return
        }
        me.state = Check.Busy
        try {
            val info = Net.discover(base)
            name = info.name
            me.state = Check.Found(info.name, if (info.outdated) ctx.getString(R.string.setup_server_outdated) else null)
            val candidates = if (meIsLocal) info.tailscale else info.lan
            val port = Net.portOf(base).takeIf { it > 0 } ?: info.port
            if (candidates.isNotEmpty() && (other.text.isBlank() || other.auto)) {
                val v = Net.display(Net.normalize(candidates.first(), port))
                if (v != other.text) {
                    other.text = v
                    other.auto = true
                }
            }
            if (meIsLocal) {
                tsHint = if (info.knowsAddresses && info.tailscale.isEmpty() && ts.text.isBlank())
                    ctx.getString(R.string.setup_ts_inactive) else null
            }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            android.util.Log.w("NPApp", "Prüfung von $base fehlgeschlagen", e)
            me.state = Check.Failed(Net.friendly(ctx, e, tailscale = !meIsLocal))
        }
    }

    LaunchedEffect(local.text) {
        if (!local.auto) delay(650)
        if (local.text.isBlank() || Net.looksLikeHost(local.text)) check(local, ts, true) else local.state = Check.Idle
    }
    LaunchedEffect(ts.text) {
        if (!ts.auto) delay(650)
        if (ts.text.isBlank() || Net.looksLikeHost(ts.text)) check(ts, local, false) else ts.state = Check.Idle
    }

    val reachable = local.state is Check.Found || ts.state is Check.Found
    val canConnect = reachable && (pw.isNotBlank() || session != null) && !busy

    fun connect() {
        if (!canConnect) return
        scope.launch {
            busy = true
            error = null
            val l = Net.normalize(local.text)
            val t = Net.normalize(ts.text)
            val via = if (local.state is Check.Found) l else t
            try {
                val token = if (pw.isNotBlank()) Net.login(via, pw) else session!!
                Session.store(token, l, t)
                prefs.local = l
                prefs.tailscale = t
                prefs.name = name
                onDone()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                error = Net.friendly(ctx, e)
            } finally {
                busy = false
            }
        }
    }

    Column(
        Modifier
            .fillMaxSize()
            .background(p.bg)
            .windowInsetsPadding(WindowInsets.safeDrawing)
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 20.dp),
    ) {
        Spacer(Modifier.height(8.dp))
        if (canCancel) {
            TextButton(onClick = onCancel, contentPadding = PaddingValues(horizontal = 4.dp)) {
                Icon(Icons.AutoMirrored.Rounded.ArrowBack, null, tint = p.text)
                Spacer(Modifier.width(6.dp))
                Text(stringResource(R.string.back), color = p.text, fontWeight = FontWeight.SemiBold)
            }
            Spacer(Modifier.height(8.dp))
        } else {
            Spacer(Modifier.height(28.dp))
        }
        Logo()
        Spacer(Modifier.height(20.dp))
        Text(
            stringResource(if (canCancel) R.string.connection else R.string.setup_title_new),
            color = p.text, fontSize = 30.sp, lineHeight = 36.sp, fontWeight = FontWeight.SemiBold, letterSpacing = (-0.6).sp,
        )
        Spacer(Modifier.height(8.dp))
        Text(
            stringResource(R.string.setup_intro),
            color = p.muted, fontSize = 15.sp, lineHeight = 21.sp,
        )
        Spacer(Modifier.height(26.dp))

        SectionLabel(stringResource(R.string.setup_section_addresses))
        Section {
            AddressRow(
                Icons.Rounded.Wifi, stringResource(R.string.home), stringResource(R.string.setup_local_sub), local,
                stringResource(R.string.setup_local_placeholder), null,
            ) {
                local.text = it
                local.auto = false
                error = null
            }
            HorizontalDivider(color = p.line)
            AddressRow(
                Icons.Rounded.VpnLock, stringResource(R.string.away), stringResource(R.string.setup_ts_sub), ts,
                stringResource(R.string.setup_ts_placeholder), tsHint,
            ) {
                ts.text = it
                ts.auto = false
                error = null
            }
        }
        Spacer(Modifier.height(22.dp))

        SectionLabel(stringResource(R.string.setup_section_signin))
        Section {
            Column(Modifier.padding(16.dp)) {
                Input(
                    value = pw,
                    onChange = { pw = it; error = null },
                    placeholder = stringResource(if (session != null) R.string.setup_pw_keep else R.string.setup_pw_placeholder),
                    keyboard = KeyboardOptions(keyboardType = KeyboardType.Password, imeAction = ImeAction.Done, autoCorrectEnabled = false),
                    actions = KeyboardActions(onDone = { connect() }),
                    visual = if (showPw) VisualTransformation.None else PasswordVisualTransformation(),
                    trailing = {
                        IconButton(onClick = { showPw = !showPw }) {
                            Icon(
                                if (showPw) Icons.Rounded.VisibilityOff else Icons.Rounded.Visibility,
                                stringResource(if (showPw) R.string.setup_pw_hide else R.string.setup_pw_show),
                                tint = p.muted,
                            )
                        }
                    },
                )
                Spacer(Modifier.height(8.dp))
                Text(stringResource(R.string.setup_pw_note), color = p.muted, fontSize = 12.5.sp)
            }
        }

        error?.let {
            Spacer(Modifier.height(14.dp))
            Pill(Tone.BAD, it)
        }
        Spacer(Modifier.height(24.dp))
        PillButton(
            text = stringResource(if (canCancel) R.string.save else R.string.connect),
            onClick = { connect() },
            enabled = canConnect,
            busy = busy,
            modifier = Modifier.fillMaxWidth(),
        )
        Spacer(Modifier.height(14.dp))
        Text(
            stringResource(R.string.setup_footer),
            color = p.muted, fontSize = 12.5.sp, lineHeight = 17.sp, textAlign = TextAlign.Center, modifier = Modifier.fillMaxWidth(),
        )
        Spacer(Modifier.height(28.dp))
    }
}

@Composable
private fun AddressRow(
    icon: ImageVector,
    title: String,
    sub: String,
    a: Addr,
    placeholder: String,
    hint: String?,
    onChange: (String) -> Unit,
) {
    val p = LocalPal.current
    Column(Modifier.padding(16.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Box(Modifier.size(38.dp).clip(RoundedCornerShape(12.dp)).background(p.well), contentAlignment = Alignment.Center) {
                Icon(icon, null, tint = p.text, modifier = Modifier.size(20.dp))
            }
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                Text(title, color = p.text, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
                Text(sub, color = p.muted, fontSize = 12.5.sp)
            }
            if (a.auto) {
                Text(
                    stringResource(R.string.setup_auto_badge), color = Color14, fontSize = 11.sp, fontWeight = FontWeight.Bold,
                    modifier = Modifier.clip(RoundedCornerShape(50)).background(p.mint).padding(horizontal = 9.dp, vertical = 3.dp),
                )
            }
        }
        Spacer(Modifier.height(12.dp))
        Input(
            value = a.text,
            onChange = onChange,
            placeholder = placeholder,
            keyboard = KeyboardOptions(keyboardType = KeyboardType.Uri, imeAction = ImeAction.Next, autoCorrectEnabled = false),
        )
        Spacer(Modifier.height(10.dp))
        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            when (val s = a.state) {
                Check.Idle -> if (hint == null) Text(stringResource(R.string.setup_addr_hint), color = p.muted, fontSize = 12.5.sp)
                Check.Busy -> Pill(Tone.NEUTRAL, stringResource(R.string.setup_checking), busy = true)
                is Check.Found -> {
                    Pill(Tone.OK, stringResource(R.string.setup_found, s.name))
                    s.note?.let { Pill(Tone.WARN, it) }
                }
                is Check.Failed -> Pill(
                    if (a.auto) Tone.WARN else Tone.BAD,
                    if (a.auto) stringResource(R.string.setup_from_server, s.msg) else s.msg,
                )
            }
            hint?.let { Text(it, color = p.muted, fontSize = 12.5.sp, lineHeight = 17.sp) }
        }
    }
}

private val Color14 = androidx.compose.ui.graphics.Color(0xFF14202A)
