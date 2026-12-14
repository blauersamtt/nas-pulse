// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 zerokool
package ch.naspulse.app

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue

class MainActivity : ComponentActivity() {
    private val hooks = ActivityHooks()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        val prefs = Prefs(this)
        setContent {
            NPTheme(isSystemInDarkTheme()) {
                val ready = prefs.configured && Session.token(prefs.local, prefs.tailscale) != null
                var screen by rememberSaveable { mutableStateOf(if (ready) "main" else "setup") }
                when (screen) {
                    "setup" -> SetupScreen(
                        prefs = prefs,
                        canCancel = prefs.configured && Session.token(prefs.local, prefs.tailscale) != null,
                        onDone = { screen = "main" },
                        onCancel = { screen = "main" },
                    )
                    else -> MainScreen(prefs, hooks, onEdit = { screen = "setup" }, onLoggedOut = { screen = "setup" })
                }
            }
        }
    }

    override fun onResume() {
        super.onResume()
        hooks.onResume?.invoke()
    }

    override fun onPause() {
        hooks.onPause?.invoke()
        super.onPause()
    }
}
