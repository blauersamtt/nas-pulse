# NAS Pulse – Monitor für Unraid
# Copyright (C) 2026 zerokool
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mehrere Server: dieses NAS Pulse bindet weitere NAS-Pulse-Instanzen ein (z. B. ein Offsite-Server über Tailscale).

Jede Instanz hat einen eigenen Zugangsschlüssel („link_key“). Die Hauptinstanz kennt Adresse und Schlüssel der anderen,
leitet API-Aufrufe und Live-Daten weiter und warnt, wenn ein Server nicht mehr erreichbar ist. Der Browser braucht
dafür keinen eigenen Zugang zum anderen Server – nur die Hauptinstanz muss ihn erreichen.
"""
from __future__ import annotations

import asyncio
import base64
import hmac
import json
import logging
import os
import re
import secrets
import time
from urllib.parse import urlsplit

import httpx

from .config import S
from .i18n import L

log = logging.getLogger("nas-pulse.remotes")

MAX = 10
OFFLINE_AFTER = 180  # Sekunden ohne Antwort, bevor gewarnt wird


def _load(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def clean_url(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    if url and "://" not in url:
        url = "http://" + url
    p = urlsplit(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ValueError(L("Adresse wie http://100.101.102.103:8765 oder http://offsite-nas:8765",
                           "Address like http://100.101.102.103:8765 or http://offsite-nas:8765"))
    if p.path not in ("", "/") or p.query or p.fragment or p.username:
        raise ValueError(L("Nur Adresse und Port angeben, ohne Pfad", "Only enter address and port, without a path"))
    return f"{p.scheme}://{p.netloc}"


def parse_code(code: str) -> dict:
    """Verbindungscode aus dem Einrichtungsskript: npkc_ + base64url(JSON {u, k, n})."""
    raw = code.strip()[5:]
    try:
        d = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
    except (ValueError, TypeError):
        raise ValueError(L("Der Verbindungscode ist unvollständig – bitte ganz kopieren",
                           "The connection code is incomplete – please copy all of it"))
    if not isinstance(d, dict) or not str(d.get("k", "")).startswith("npk_"):
        raise ValueError(L("Das ist kein Verbindungscode von NAS Pulse", "This is not a NAS Pulse connection code"))
    return {"url": str(d.get("u") or ""), "key": str(d["k"]), "name": str(d.get("n") or "")}


class Remotes:
    def __init__(self) -> None:
        self.on_event = None
        self.f = S.data_dir / "remotes.json"
        self.items: list[dict] = [x for x in _load(self.f, []) if isinstance(x, dict) and x.get("id")]
        self.state: dict[str, dict] = {}
        self._key: str | None = None
        self.client = httpx.AsyncClient(timeout=httpx.Timeout(30, connect=8), follow_redirects=False)

    # ------------------------------------------------------------ eigener Schlüssel
    @property
    def _kf(self):
        return S.data_dir / "link_key"

    def key(self, create: bool = True) -> str:
        if not self._key:
            try:
                self._key = self._kf.read_text().strip()
            except OSError:
                self._key = ""
        if len(self._key) < 24 and create:
            self.rotate()
        return self._key or ""

    def rotate(self) -> str:
        self._key = "npk_" + secrets.token_urlsafe(30)
        self._kf.write_text(self._key)
        try:
            os.chmod(self._kf, 0o600)
        except OSError:
            pass
        return self._key

    def key_ok(self, given: str) -> bool:
        k = self.key(create=False)
        return bool(k) and len(given) >= 24 and hmac.compare_digest(given.encode(), k.encode())

    # ------------------------------------------------------------ Liste
    def save(self) -> None:
        tmp = self.f.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.items, ensure_ascii=False, indent=1), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(self.f)

    def get(self, rid: str) -> dict | None:
        return next((x for x in self.items if x["id"] == rid), None)

    def public(self) -> list[dict]:
        out = []
        for x in self.items:
            st = {k: v for k, v in self.state.get(x["id"], {"ok": None}).items() if k != "warned"}
            out.append({"id": x["id"], "name": x["name"], "url": x["url"], **st})
        return out

    def headers(self, it: dict) -> dict:
        return {"Authorization": f"Bearer {it['key']}"}

    async def probe(self, url: str, key: str) -> dict:
        t0 = time.time()
        try:
            r = await self.client.get(f"{url}/api/me", headers={"Authorization": f"Bearer {key}"}, timeout=10)
            d = r.json()
        except (httpx.HTTPError, ValueError) as e:
            return {"ok": False, "auth": None, "error": L(f"nicht erreichbar ({type(e).__name__})", f"unreachable ({type(e).__name__})")}
        ms = round((time.time() - t0) * 1000)
        if not isinstance(d, dict) or "version" not in d:
            return {"ok": False, "auth": None, "error": L("das ist kein NAS Pulse", "this is not NAS Pulse")}
        if not d.get("auth"):
            return {"ok": False, "auth": False, "version": d.get("version"), "latency_ms": ms,
                    "error": L("Zugangsschlüssel stimmt nicht", "access key is wrong") if "link" in d
                    else L("dieses NAS Pulse ist zu alt (ab 1.6.0 nötig)", "this NAS Pulse is too old (1.6.0 or later required)")}
        return {"ok": True, "auth": True, "version": d.get("version"), "name": d.get("name"), "latency_ms": ms, "error": None}

    async def add(self, name: str, url: str, key: str, rid: str | None = None) -> dict:
        if (key or "").strip().startswith("npkc_"):
            c = parse_code(key)
            key, url, name = c["key"], url.strip() or c["url"], name.strip() or c["name"]
        url = clean_url(url)
        name = re.sub(r"\s+", " ", (name or "").strip())[:40]
        old = self.get(rid) if rid else None
        if rid and not old:
            raise KeyError(rid)
        key = (key or "").strip() or (old or {}).get("key", "")
        if not key:
            raise ValueError(L("Zugangsschlüssel fehlt – steht beim anderen NAS Pulse unter Einstellungen → Server",
                               "Access key missing – find it on the other NAS Pulse under Settings → Servers"))
        if not old and len(self.items) >= MAX:
            raise ValueError(L(f"Höchstens {MAX} Server", f"At most {MAX} servers"))
        if any(x["url"] == url and x["id"] != rid for x in self.items):
            raise ValueError(L("Diesen Server gibt es schon", "This server already exists"))
        st = await self.probe(url, key)
        if not st["ok"]:
            raise ValueError(L(f"Verbindung klappt nicht: {st['error']}", f"Connection failed: {st['error']}"))
        it = old or {"id": secrets.token_hex(3)}
        it.update(name=name or st.get("name") or urlsplit(url).hostname, url=url, key=key)
        if not old:
            self.items.append(it)
        self.state[it["id"]] = {**st, "since": time.time(), "checked": time.time()}
        self.save()
        return it

    def delete(self, rid: str) -> bool:
        n = len(self.items)
        self.items = [x for x in self.items if x["id"] != rid]
        self.state.pop(rid, None)
        if len(self.items) != n:
            self.save()
            return True
        return False

    # ------------------------------------------------------------ Überwachung
    def _emit(self, level: str, msg: str) -> None:
        if self.on_event:
            self.on_event(level, "remote", msg)

    async def check(self, it: dict) -> None:
        st = await self.probe(it["url"], it["key"])
        now = time.time()
        old = self.state.get(it["id"], {})
        st["since"] = old["since"] if "since" in old and bool(old.get("ok")) == st["ok"] else now
        st["warned"] = old.get("warned", False)
        st["checked"] = now
        if not st["ok"] and not st["warned"] and now - st["since"] >= OFFLINE_AFTER:
            st["warned"] = True
            self._emit("warn", L(f"Server „{it['name']}“ antwortet nicht: {st['error']}", f"Server “{it['name']}” is not responding: {st['error']}"))
        elif st["ok"] and st["warned"]:
            st["warned"] = False
            self._emit("info", L(f"Server „{it['name']}“ ist wieder erreichbar", f"Server “{it['name']}” is reachable again"))
        self.state[it["id"]] = st

    async def loop(self) -> None:
        while True:
            if self.items:
                await asyncio.gather(*(self.check(it) for it in list(self.items)), return_exceptions=True)
            await asyncio.sleep(30)
