# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 zerokool
"""Glasfaser-Modem mit Sagemcom-Oberfläche (z. B. „Fiber Box X6“).

Liest genau die Werte, die das Modem auch auf seiner Login-Seite allen zeigt: Empfangs- und Sendepegel
der Glasfaser, Temperatur des Glasfasermoduls, Firmware, WAN-IP und IPv6-Präfix. Dafür nutzt es –
wie die Login-Seite selbst – das eingebaute Gast-Konto „guest“ ohne Passwort. Kein Admin-Passwort,
nur getValue, es wird nichts verändert.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
import re
import time

import httpx

from .config import S
from .i18n import L

log = logging.getLogger("naspulse")
OPT = "Device/Optical/Interfaces/Interface[@uid='1']/"
XPATHS = {
    "rx": OPT + "OpticalSignalLevel",          # tausendstel dBm
    "tx": OPT + "TransmitOpticalLevel",        # tausendstel dBm
    "temp": OPT + "Temperature",               # tausendstel °C
    "fw": "Device/DeviceInfo/SoftwareVersion",
    "wan_ip": "Device/IP/Interfaces/Interface[@uid='2']/IPv4Addresses/IPv4Address[@uid='1']/IPAddress",
    "ipv6": "Device/IP/Interfaces/Interface[@uid='2']/IPv6Prefixes/IPv6Prefix[@uid='5']/Prefix",
    "olt": "Device/Optical/G988/General/OltG/OltVendorId",
}
# Empfangspegel einer GPON/XGS-PON-Leitung: gut etwa −8 bis −25 dBm, darunter wird es knapp
RX_WARN, RX_CRIT, RX_HIGH = -25.0, -27.0, -8.0
TEMP_WARN = 70.0


def _h(s: str) -> str:
    return hashlib.sha512(s.encode()).hexdigest()


def _json(raw: str) -> dict:
    # Die Box liefert teils ein Komma zu viel vor } oder ]
    return json.loads(re.sub(r",\s*([}\]])", r"\1", raw))


def rx_quality(rx: float | None) -> str | None:
    if rx is None:
        return None
    if rx > RX_HIGH or rx < RX_CRIT:
        return "crit"
    if rx < RX_WARN:
        return "warn"
    return "ok"


class SagemcomGuest:
    """Minimaler XMO-Client (Sagemcom /cgi/json-req), nur Gast-Sitzung und getValue."""

    def __init__(self, base: str, user: str = "guest", password: str = "") -> None:
        self.url = base.rstrip("/") + "/cgi/json-req"
        self.user, self.pw_hash = user, _h(password)
        self.sid, self.nonce, self.rid = 0, "", 0

    async def _call(self, c: httpx.AsyncClient, actions: list) -> dict:
        rid, self.rid = self.rid, self.rid + 1
        cn = random.randint(0, 2**32 - 1)
        ha1 = _h(f"{self.user}:{self.nonce}:{self.pw_hash}")
        req = {"request": {"id": rid, "session-id": self.sid, "priority": True, "actions": actions,
                           "cnonce": cn, "auth-key": _h(f"{ha1}:{rid}:{cn}:JSON:/cgi/json-req")}}
        r = await c.post(self.url, data={"req": json.dumps(req)})
        r.raise_for_status()
        return _json(r.text)["reply"]

    async def read(self, c: httpx.AsyncClient, xpaths: dict[str, str]) -> dict:
        reply = await self._call(c, [{"id": 0, "method": "logIn", "parameters": {
            "user": self.user, "persistent": "true",
            "session-options": {"nss": [{"name": "gtw", "uri": "http://sagemcom.com/gateway-data"}], "language": "ident",
                                "context-flags": {"get-content-name": True, "local-time": True}, "capability-depth": 0,
                                "capability-flags": {"name": False, "default-value": False, "restriction": False, "description": False},
                                "time-format": "ISO_8601"}}}])
        act = (reply.get("actions") or [{}])[0]
        if not act.get("callbacks"):
            raise PermissionError(L("Gast-Zugang abgelehnt: ", "Guest access rejected: ")
                                  + str((act.get("error") or reply.get("error") or {}).get("description")))
        p = act["callbacks"][0]["parameters"]
        self.sid, self.nonce = p["id"], p["nonce"]
        keys = list(xpaths)
        reply = await self._call(c, [{"id": i, "method": "getValue", "xpath": xpaths[k]} for i, k in enumerate(keys)])
        out = {}
        for a in reply.get("actions") or []:
            cb = a.get("callbacks") or []
            if cb and a.get("id") is not None and a["id"] < len(keys):
                out[keys[a["id"]]] = (cb[0].get("parameters") or {}).get("value")
        try:
            await self._call(c, [{"id": 0, "method": "logOut"}])
        except Exception:  # Abmelden ist nur Höflichkeit, die Gast-Sitzung läuft sonst ab
            pass
        return out


def _num(v, div=1000.0):
    try:
        return round(float(v) / div, 2)
    except (TypeError, ValueError):
        return None


def _olt(v) -> str | None:
    try:
        return bytes.fromhex(str(v)).decode("ascii").strip() or None
    except (ValueError, UnicodeDecodeError):
        return None


async def fetch_modem(url: str) -> dict:
    base = url.strip().rstrip("/")
    if not base.startswith(("http://", "https://")):
        base = "http://" + base
    async with httpx.AsyncClient(timeout=8, verify=False, follow_redirects=False) as c:
        v = await SagemcomGuest(base).read(c, XPATHS)
    if not v:
        raise RuntimeError(L("Das Modem lieferte keine Werte – ist es eine Sagemcom-Box?",
                             "The modem returned no values – is it a Sagemcom box?"))
    rx = _num(v.get("rx"))
    return {"enabled": True, "ok": True, "error": None, "ts": time.time(), "kind": "sagemcom", "url": base,
            "rx_dbm": rx, "tx_dbm": _num(v.get("tx")), "temp_c": _num(v.get("temp")), "rx_q": rx_quality(rx),
            "fw": v.get("fw"), "wan_ip": v.get("wan_ip"), "ipv6_prefix": v.get("ipv6"), "olt": _olt(v.get("olt"))}


def describe_error(e: Exception) -> str:
    if isinstance(e, PermissionError):
        return str(e)
    if isinstance(e, httpx.ConnectError):
        return L("Keine Verbindung – Adresse prüfen (z. B. http://192.168.1.1)", "No connection – check the address (e.g. http://192.168.1.1)")
    if isinstance(e, httpx.TimeoutException):
        return L("Zeitüberschreitung – das Modem antwortet nicht", "Timed out – the modem is not responding")
    if isinstance(e, httpx.HTTPStatusError):
        code = e.response.status_code
        return L(f"Das Modem meldet HTTP {code} – ist es eine Sagemcom-Box (z. B. Fiber Box)?",
                 f"The modem returned HTTP {code} – is it a Sagemcom box (e.g. Fiber Box)?")
    if isinstance(e, (ValueError, KeyError)):
        return L("Unerwartete Antwort – ist es eine Sagemcom-Box (z. B. Fiber Box)?",
                 "Unexpected response – is it a Sagemcom box (e.g. Fiber Box)?")
    return f"{type(e).__name__}: {e}"[:200]


class Modem:
    def __init__(self) -> None:
        self.state: dict = {"enabled": False}
        self.on_event = None
        self._cfg = None
        self._was_ok: bool | None = None
        self._rx_lvl: str | None = None
        self._hot = False
        self._ip: str | None = None

    def _event(self, level: str, msg: str) -> None:
        if self.on_event:
            self.on_event(level, "modem", msg)

    async def poll(self) -> None:
        if S.modem_url != self._cfg:  # Einstellung geändert: frisch beginnen, keine Fehlalarme
            self._cfg, self._was_ok, self._rx_lvl, self._hot, self._ip = S.modem_url, None, None, False, None
        if not S.modem_url:
            self.state = {"enabled": False}
            return
        try:
            st = await fetch_modem(S.modem_url)
        except Exception as e:
            msg = describe_error(e)
            keep = {k: v for k, v in self.state.items() if k in ("fw", "wan_ip", "ipv6_prefix", "olt", "url")}
            self.state = {**keep, "enabled": True, "ok": False, "error": msg, "ts": time.time()}
            if self._was_ok:
                self._event("warn", L(f"Modem nicht erreichbar: {msg}", f"Modem unreachable: {msg}"))
            self._was_ok = False
            return
        if self._was_ok is False and self._rx_lvl is not None:
            self._event("info", L("Modem wieder erreichbar", "Modem reachable again"))
        self._was_ok = True
        self.check(st)
        self.state = st

    def check(self, st: dict) -> None:
        first = self._rx_lvl is None
        q = st.get("rx_q")
        if q and not first and q != self._rx_lvl:
            if q == "ok":
                self._event("info", L(f"Glasfaser-Signal wieder gut ({st['rx_dbm']:.1f} dBm)", f"Fiber signal good again ({st['rx_dbm']:.1f} dBm)"))
            else:
                self._event("crit" if q == "crit" else "warn",
                            L(f"Glasfaser-Signal {'kritisch' if q == 'crit' else 'schwach'}: {st['rx_dbm']:.1f} dBm (gut: −8 bis −25 dBm)",
                              f"Fiber signal {'critical' if q == 'crit' else 'weak'}: {st['rx_dbm']:.1f} dBm (good: −8 to −25 dBm)"))
        elif q and q != "ok" and first:
            self._event("warn", L(f"Glasfaser-Signal ausserhalb des guten Bereichs: {st['rx_dbm']:.1f} dBm",
                                  f"Fiber signal outside the good range: {st['rx_dbm']:.1f} dBm"))
        if q:
            self._rx_lvl = q
        hot = (st.get("temp_c") or 0) >= TEMP_WARN
        if hot and not self._hot:
            self._event("warn", L(f"Glasfaser-Modul im Modem ist heiss: {st['temp_c']:.0f} °C",
                                  f"Fiber module in the modem is hot: {st['temp_c']:.0f} °C"))
        self._hot = hot
        ip = st.get("wan_ip")
        if ip and self._ip and ip != self._ip:
            self._event("info", L("Öffentliche IPv4-Adresse hat gewechselt", "Public IPv4 address changed"))
        if ip:
            self._ip = ip

    async def loop(self) -> None:
        while True:
            if S.demo:
                from .demo import demo_modem
                self.state = demo_modem()
            else:
                await self.poll()
            await asyncio.sleep(60)
