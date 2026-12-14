# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 zerokool
"""Sprache: Deutsch oder Englisch.

L("Deutsch", "English") gibt den Text in der aktuellen Sprache zurück:
- bei einer Anfrage aus der Oberfläche die Sprache des Browsers (Header X-NP-Lang),
- sonst (Hintergrund: Meldungen, Benachrichtigungen, Live-Daten) die Server-Sprache.

Server-Sprache: Einstellung „Sprache“ (NP_LANG), sonst die Sprache, mit der die Oberfläche zuletzt
geöffnet wurde, sonst Deutsch bei deutschsprachiger Zeitzone, sonst Englisch.

Texte, die beim Import feststehen (Tabellen, Einstellungsfelder), als Txt("…", "…") ablegen und
erst bei der Ausgabe mit tr() auflösen.
"""
from __future__ import annotations

import contextvars
import os

LANGS = ("de", "en")
_DE_TZ = {"Europe/Zurich", "Europe/Berlin", "Europe/Vienna", "Europe/Busingen", "Europe/Vaduz", "Europe/Luxembourg"}
_req: contextvars.ContextVar[str | None] = contextvars.ContextVar("np_lang", default=None)
_seen: str | None = None
_seen_loaded = False


def norm(v) -> str:
    v = str(v or "").strip().lower()[:2]
    return v if v in LANGS else ""


def _seen_file():
    from .config import S
    return S.data_dir / "ui_lang"


def _load_seen() -> None:
    global _seen, _seen_loaded
    _seen_loaded = True
    try:
        _seen = norm(_seen_file().read_text(encoding="utf-8")) or None
    except OSError:
        _seen = None


def server_lang() -> str:
    from .config import S
    v = norm(getattr(S, "lang", ""))
    if v:
        return v
    if not _seen_loaded:
        _load_seen()
    if _seen:
        return _seen
    return "de" if os.environ.get("TZ", "") in _DE_TZ else "en"


def lang() -> str:
    return _req.get() or server_lang()


def L(de: str, en: str) -> str:
    return en if lang() == "en" else de


class Txt(tuple):
    """Text in beiden Sprachen, aufgelöst erst bei der Ausgabe (tr)."""

    def __new__(cls, de: str, en: str):
        return super().__new__(cls, (de, en))

    def __str__(self) -> str:
        return L(self[0], self[1])


def tr(v):
    """Txt in Dicts, Listen und Tupeln durch den Text in der aktuellen Sprache ersetzen."""
    if isinstance(v, Txt):
        return str(v)
    if isinstance(v, dict):
        return {k: tr(x) for k, x in v.items()}
    if isinstance(v, list):
        return [tr(x) for x in v]
    if isinstance(v, tuple):
        return tuple(tr(x) for x in v)
    return v


def use_request_lang(value) -> None:
    """Sprache der laufenden Anfrage setzen und als zuletzt gesehene Sprache merken."""
    global _seen
    v = norm(value)
    if not v:
        return
    _req.set(v)
    if not _seen_loaded:
        _load_seen()
    if v != _seen:
        _seen = v
        try:
            _seen_file().write_text(v, encoding="utf-8")
        except OSError:
            pass
