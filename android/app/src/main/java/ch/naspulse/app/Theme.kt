// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 zerokool
package ch.naspulse.app

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.requiredSize
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

/** Farben wie in der Weboberfläche (Corbel-Design). */
data class Pal(
    val bg: Color, val surface: Color, val well: Color, val line: Color,
    val text: Color, val muted: Color, val pill: Color, val onPill: Color,
    val up: Color, val upSoft: Color, val down: Color, val downSoft: Color,
    val warn: Color, val warnSoft: Color, val mint: Color,
)

val LightPal = Pal(
    bg = Color(0xFFE6ECEF), surface = Color(0xFFFBFCFD), well = Color(0x0F14202A), line = Color(0x1A14202A),
    text = Color(0xFF14202A), muted = Color(0xFF4C5A65), pill = Color(0xFF14202A), onPill = Color(0xFFF3F7F8),
    up = Color(0xFF22735C), upSoft = Color(0xFFD5EEE4), down = Color(0xFFB1412A), downSoft = Color(0xFFF8E1DA),
    warn = Color(0xFF85580A), warnSoft = Color(0xFFF5EAD2), mint = Color(0xFFA7E1CA),
)
val DarkPal = Pal(
    bg = Color(0xFF0C1216), surface = Color(0xFF172129), well = Color(0x11FFFFFF), line = Color(0x18FFFFFF),
    text = Color(0xFFE8EEF1), muted = Color(0xFFA7B3BB), pill = Color(0xFFE8EEF1), onPill = Color(0xFF0F171C),
    up = Color(0xFF6FD3B0), upSoft = Color(0x216FD3B0), down = Color(0xFFF2937C), downSoft = Color(0x21F2937C),
    warn = Color(0xFFE8BD62), warnSoft = Color(0x21E8BD62), mint = Color(0xFFA7E1CA),
)

val LocalPal = staticCompositionLocalOf { LightPal }

@Composable
fun NPTheme(dark: Boolean, content: @Composable () -> Unit) {
    val p = if (dark) DarkPal else LightPal
    val scheme = if (dark) {
        darkColorScheme(primary = p.pill, onPrimary = p.onPill, background = p.bg, onBackground = p.text, surface = p.surface,
            onSurface = p.text, onSurfaceVariant = p.muted, outline = p.line, error = p.down, surfaceContainerLow = p.surface)
    } else {
        lightColorScheme(primary = p.pill, onPrimary = p.onPill, background = p.bg, onBackground = p.text, surface = p.surface,
            onSurface = p.text, onSurfaceVariant = p.muted, outline = p.line, error = p.down, surfaceContainerLow = p.surface)
    }
    CompositionLocalProvider(LocalPal provides p) { MaterialTheme(colorScheme = scheme, content = content) }
}

@Composable
fun Logo(size: Dp = 56.dp) {
    Box(
        Modifier.size(size).clip(RoundedCornerShape(size * 0.32f)).background(Color(0xFF14202A)),
        contentAlignment = Alignment.Center,
    ) {
        Icon(painterResource(R.drawable.ic_launcher_foreground), null, tint = Color(0xFFA7E1CA), modifier = Modifier.requiredSize(size * 1.55f))
    }
}

enum class Tone { OK, BAD, WARN, NEUTRAL }

/** Status-Pille mit Punkt, wie „● Verbunden" in Fabric/ChatGPT (Mobbin). */
@Composable
fun Pill(tone: Tone, text: String, busy: Boolean = false) {
    val p = LocalPal.current
    val (bg, fg) = when (tone) {
        Tone.OK -> p.upSoft to p.up
        Tone.BAD -> p.downSoft to p.down
        Tone.WARN -> p.warnSoft to p.warn
        Tone.NEUTRAL -> p.well to p.muted
    }
    Row(
        Modifier.clip(RoundedCornerShape(14.dp)).background(bg).padding(horizontal = 10.dp, vertical = 5.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (busy) CircularProgressIndicator(Modifier.size(10.dp), color = fg, strokeWidth = 1.5.dp)
        else Box(Modifier.size(7.dp).clip(CircleShape).background(fg))
        Spacer(Modifier.width(7.dp))
        Text(text, color = fg, fontSize = 12.5.sp, fontWeight = FontWeight.SemiBold, lineHeight = 16.sp)
    }
}

@Composable
fun PillButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    busy: Boolean = false,
    primary: Boolean = true,
) {
    val p = LocalPal.current
    val bg = if (primary) p.pill else p.well
    val fg = if (primary) p.onPill else p.text
    Button(
        onClick = onClick,
        modifier = modifier.height(52.dp),
        enabled = enabled && !busy,
        shape = RoundedCornerShape(50),
        colors = ButtonDefaults.buttonColors(
            containerColor = bg, contentColor = fg,
            disabledContainerColor = bg.copy(alpha = if (primary) .35f else .5f), disabledContentColor = fg.copy(alpha = .75f),
        ),
        elevation = null,
    ) {
        if (busy) CircularProgressIndicator(Modifier.size(18.dp), color = fg, strokeWidth = 2.dp)
        else Text(text, fontWeight = FontWeight.SemiBold, fontSize = 15.sp)
    }
}

@Composable
fun Section(content: @Composable ColumnScope.() -> Unit) {
    val p = LocalPal.current
    val shape = RoundedCornerShape(24.dp)
    Column(
        Modifier.fillMaxWidth().clip(shape).background(p.surface).border(1.dp, p.line, shape),
        verticalArrangement = Arrangement.Top,
        content = content,
    )
}

@Composable
fun SectionLabel(text: String) {
    val p = LocalPal.current
    Text(text.uppercase(), color = p.muted, fontSize = 12.sp, fontWeight = FontWeight.Bold, letterSpacing = 0.8.sp,
        modifier = Modifier.padding(start = 6.dp, bottom = 8.dp))
}

@Composable
fun Input(
    value: String,
    onChange: (String) -> Unit,
    placeholder: String,
    keyboard: KeyboardOptions,
    modifier: Modifier = Modifier,
    actions: KeyboardActions = KeyboardActions.Default,
    visual: VisualTransformation = VisualTransformation.None,
    trailing: (@Composable () -> Unit)? = null,
) {
    val p = LocalPal.current
    OutlinedTextField(
        value = value,
        onValueChange = onChange,
        modifier = modifier.fillMaxWidth(),
        placeholder = { Text(placeholder, color = p.muted.copy(alpha = .7f)) },
        singleLine = true,
        shape = RoundedCornerShape(16.dp),
        keyboardOptions = keyboard,
        keyboardActions = actions,
        visualTransformation = visual,
        trailingIcon = trailing,
        colors = OutlinedTextFieldDefaults.colors(
            focusedBorderColor = p.text, unfocusedBorderColor = p.line,
            focusedTextColor = p.text, unfocusedTextColor = p.text, cursorColor = p.text,
            focusedContainerColor = Color.Transparent, unfocusedContainerColor = p.well,
        ),
    )
}
