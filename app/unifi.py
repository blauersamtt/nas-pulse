# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 zerokool
"""UniFi-Netzwerk (UDM, UDM Pro/SE, UCG, Cloud Key) über die offizielle Network-API mit API-Key.

Offiziell (UniFi Network ab 9.x, Schlüssel unter Einstellungen → Control Plane → Integrations):
  /proxy/network/integration/v1/info, /sites, /sites/{id}/devices, …/statistics/latest, /sites/{id}/clients
Zusätzlich wird versucht, die ältere interne Schnittstelle mit demselben Schlüssel zu lesen
(stat/health für WAN-Latenz und Anbieter, stat/sta für Datenraten je Client). Lehnt die UDM das ab,
fehlen nur diese Zusatzwerte.
Es wird nur gelesen, nie etwas an der UniFi-Konfiguration geändert.
"""
from __future__ import annotations

import asyncio
import logging
import time
from urllib.parse import urlsplit

import httpx

from .config import S
from .i18n import L, Txt

log = logging.getLogger("naspulse")
STATE_TXT = {"ONLINE": "online", "OFFLINE": "offline", "PENDING_ADOPTION": Txt("wartet auf Übernahme", "pending adoption"),
             "UPDATING": Txt("wird aktualisiert", "updating"), "GETTING_READY": Txt("startet", "getting ready"),
             "ADOPTING": Txt("wird übernommen", "adopting"), "DELETING": Txt("wird entfernt", "being removed"),
             "CONNECTION_INTERRUPTED": Txt("Verbindung unterbrochen", "connection interrupted"), "ISOLATED": Txt("isoliert", "isolated"),
             "U5G_INCORRECT_TOPOLOGY": Txt("falsche Topologie", "incorrect topology")}
DOWN = ("OFFLINE", "CONNECTION_INTERRUPTED", "ISOLATED")


def _kind(features) -> str:
    f = set(features or [])
    if "gateway" in f:
        return "gateway"
    if "accessPoint" in f:
        return "ap"
    if "switching" in f:
        return "switch"
    return "other"


def base_url(url: str) -> str:
    """https://192.168.1.1 → https://192.168.1.1/proxy/network (UniFi OS). Eigene Pfade bleiben."""
    u = (url or "").strip().rstrip("/")
    if not u:
        return ""
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    path = urlsplit(u).path
    return u if path and path != "/" else u + "/proxy/network"


def describe_error(e: Exception) -> str:
    if isinstance(e, PermissionError):
        return str(e)
    if isinstance(e, httpx.ConnectError):
        s = str(e).upper()
        if "CERTIFICATE" in s or "SSL" in s:
            return L("Zertifikat abgelehnt – „Zertifikat prüfen“ ausschalten (die UDM nutzt ein selbst ausgestelltes)",
                     "Certificate rejected – turn off “Verify certificate” (the UDM uses a self-signed one)")
        return L("Keine Verbindung – Adresse prüfen (z. B. https://192.168.1.1)", "No connection – check the address (e.g. https://192.168.1.1)")
    if isinstance(e, httpx.TimeoutException):
        return L("Zeitüberschreitung – die UDM antwortet nicht", "Timed out – the UDM is not responding")
    if isinstance(e, httpx.HTTPStatusError):
        code = e.response.status_code
        if code == 404:
            return L("Schnittstelle nicht gefunden (404) – UniFi Network ab Version 9 nötig",
                     "API not found (404) – UniFi Network 9 or later required")
        return L(f"Die UDM meldet HTTP {code}", f"The UDM returned HTTP {code}")
    if isinstance(e, (ValueError, KeyError)):
        return L("Unerwartete Antwort – ist das wirklich eine UniFi-Konsole?", "Unexpected response – is this really a UniFi console?")
    return f"{type(e).__name__}: {e}"[:200]


class UniFi:
    def __init__(self) -> None:
        self.state: dict = {"enabled": False}
        self.on_event = None
        self._known: dict[str, str] = {}   # Geräte-ID → letzter Zustand (für Ausfall-Meldungen)
        self._names: dict[str, str] = {}
        self._was_ok: bool | None = None
        self._classic_ok: bool | None = None
        self._classic_retry = 0.0
        self._cfg = None

    def _event(self, level: str, msg: str) -> None:
        if self.on_event:
            self.on_event(level, "network", msg)

    # ------------------------------------------------------------------ Abfrage
    @staticmethod
    async def _get(c: httpx.AsyncClient, path: str, **params):
        r = await c.get(path, params=params or None)
        if r.status_code in (401, 403):
            raise PermissionError(L("API-Key abgelehnt – Schlüssel prüfen (UniFi → Einstellungen → Control Plane → Integrations)",
                                    "API key rejected – check the key (UniFi → Settings → Control Plane → Integrations)"))
        r.raise_for_status()
        return r.json()

    async def _pages(self, c: httpx.AsyncClient, path: str, cap: int) -> list:
        out, off = [], 0
        while off < cap:
            d = await self._get(c, path, offset=off, limit=200)
            items = d.get("data") or []
            out += items
            off += len(items)
            if not items or off >= (d.get("totalCount") or 0):
                break
        return out

    async def fetch(self, url: str, key: str, site_name: str = "", verify: bool = False) -> dict:
        async with httpx.AsyncClient(base_url=base_url(url), headers={"X-API-KEY": key, "Accept": "application/json"},
                                     verify=verify, timeout=10, follow_redirects=False) as c:
            info = await self._get(c, "/integration/v1/info")
            sites = (await self._get(c, "/integration/v1/sites", limit=200)).get("data") or []
            if not sites:
                raise RuntimeError(L("Keine Site gefunden", "No site found"))
            want = (site_name or "").strip().lower()
            site = next((s for s in sites if want and want in (str(s.get("name", "")).lower(), str(s.get("internalReference", "")).lower())), sites[0])
            sid = site["id"]
            devs = await self._pages(c, f"/integration/v1/sites/{sid}/devices", 1000)
            clients = await self._pages(c, f"/integration/v1/sites/{sid}/clients", 3000)
            sem = asyncio.Semaphore(8)

            async def stats(d):
                if d.get("state") != "ONLINE":
                    return None
                async with sem:
                    try:
                        return await self._get(c, f"/integration/v1/sites/{sid}/devices/{d['id']}/statistics/latest")
                    except Exception:  # einzelnes Gerät ohne Statistik ist kein Fehler
                        return None
            st = await asyncio.gather(*(stats(d) for d in devs))
            classic = await self._classic(c, site.get("internalReference") or "default")
        return self._build(info, site, devs, st, clients, classic)

    @staticmethod
    def _build(info, site, devs, st, clients, classic) -> dict:
        per_dev: dict[str, int] = {}
        kinds: dict[str, int] = {}
        for cl in clients:
            kinds[cl.get("type")] = kinds.get(cl.get("type"), 0) + 1
            if cl.get("uplinkDeviceId"):
                per_dev[cl["uplinkDeviceId"]] = per_dev.get(cl["uplinkDeviceId"], 0) + 1
        devices = []
        for d, s in zip(devs, st):
            s = s or {}
            up = s.get("uplink") or {}
            devices.append({
                "id": d.get("id"), "name": d.get("name") or d.get("model") or "?", "model": d.get("model"), "kind": _kind(d.get("features")),
                "state": d.get("state"), "state_txt": str(STATE_TXT.get(d.get("state"), str(d.get("state") or "").lower())),
                "ip": d.get("ipAddress"), "mac": d.get("macAddress"), "fw": d.get("firmwareVersion"), "fw_update": bool(d.get("firmwareUpdatable")),
                "uptime": s.get("uptimeSec"), "cpu": s.get("cpuUtilizationPct"), "mem": s.get("memoryUtilizationPct"),
                "load": s.get("loadAverage1Min"), "tx_bps": up.get("txRateBps"), "rx_bps": up.get("rxRateBps"),
                "radios": [{"ghz": r.get("frequencyGHz"), "retries": r.get("txRetriesPct")} for r in ((s.get("interfaces") or {}).get("radios") or [])],
                "clients": per_dev.get(d.get("id"), 0)})
        order = {"gateway": 0, "switch": 1, "ap": 2, "other": 3}
        devices.sort(key=lambda x: (x["state"] != "ONLINE", order[x["kind"]], x["name"].lower()))
        names = {d["id"]: d["name"] for d in devices}
        if classic and classic.get("sta"):
            top = classic["sta"]
        else:  # ohne Datenraten: die zuletzt verbundenen Clients
            top = [{"name": cl.get("name") or cl.get("macAddress") or "?", "ip": cl.get("ipAddress"), "type": cl.get("type"),
                    "since": cl.get("connectedAt"), "via": names.get(cl.get("uplinkDeviceId"))}
                   for cl in sorted(clients, key=lambda x: x.get("connectedAt") or "", reverse=True)[:40]]
        gw = next((d for d in devices if d["kind"] == "gateway" and d["state"] == "ONLINE"), None)
        # Uplink-Raten des Gateways = Internet (aus Sicht des Gateways: rx = Download)
        wan = {"rx_bps": gw["rx_bps"] if gw else None, "tx_bps": gw["tx_bps"] if gw else None}
        if classic and classic.get("wan"):
            wan.update(classic["wan"])
        return {"enabled": True, "ok": True, "error": None, "ts": time.time(), "version": info.get("applicationVersion"),
                "site": site.get("name"), "devices": devices, "wan": wan, "classic": bool(classic),
                "summary": {"online": sum(d["state"] == "ONLINE" for d in devices), "total": len(devices),
                            "down": [d["name"] for d in devices if d["state"] in DOWN],
                            "updates": sum(d["fw_update"] for d in devices)},
                "clients": {"total": len(clients), "wired": kinds.get("WIRED", 0), "wireless": kinds.get("WIRELESS", 0),
                            "vpn": kinds.get("VPN", 0) + kinds.get("TELEPORT", 0), "top": top,
                            "rates": bool(classic and classic.get("sta"))}}

    async def _classic(self, c: httpx.AsyncClient, ref: str) -> dict | None:
        """Ältere, nicht offiziell dokumentierte Schnittstelle: nur nutzen, wenn die UDM sie mit dem Key herausgibt."""
        if self._classic_ok is False and time.time() < self._classic_retry:
            return None
        try:
            h = (await self._get(c, f"/api/s/{ref}/stat/health")).get("data") or []
            sta = (await self._get(c, f"/api/s/{ref}/stat/sta")).get("data") or []
        except Exception:
            self._classic_ok, self._classic_retry = False, time.time() + 1800
            return None
        self._classic_ok = True
        sub = {x.get("subsystem"): x for x in h}
        www, wanx = sub.get("www") or {}, sub.get("wan") or {}
        wan = {k: v for k, v in {"isp": wanx.get("isp_name") or wanx.get("isp_organization"), "ip": wanx.get("wan_ip"),
                                  "latency_ms": www.get("latency"), "down_mbps": www.get("xput_down"), "up_mbps": www.get("xput_up"),
                                  "drops": www.get("drops"), "status": www.get("status")}.items() if v is not None}
        top = []
        for x in sta:
            top.append({"name": x.get("name") or x.get("hostname") or x.get("mac") or "?", "ip": x.get("ip"),
                        "type": "WIRED" if x.get("is_wired") else "WIRELESS",
                        "rate": (x.get("rx_bytes-r") or 0) + (x.get("tx_bytes-r") or 0),
                        "total": (x.get("rx_bytes") or 0) + (x.get("tx_bytes") or 0),
                        "ssid": x.get("essid"), "signal": x.get("signal"), "satisfaction": x.get("satisfaction")})
        top.sort(key=lambda x: (-x["rate"], -x["total"]))
        return {"wan": wan, "sta": top[:40]}

    # ------------------------------------------------------------------ Schleife
    async def poll(self) -> None:
        cfg = (S.unifi_url, S.unifi_key, S.unifi_site, bool(S.unifi_tls_verify))
        if cfg != self._cfg:  # Einstellungen geändert: neu beginnen, keine Fehlalarme
            self._cfg, self._known, self._was_ok, self._classic_ok = cfg, {}, None, None
        if not (S.unifi_url and S.unifi_key):
            self.state = {"enabled": False}
            return
        try:
            st = await self.fetch(S.unifi_url, S.unifi_key, S.unifi_site, bool(S.unifi_tls_verify))
        except Exception as e:
            msg = describe_error(e)
            keep = {k: v for k, v in self.state.items() if k in ("devices", "clients", "wan", "version", "site", "summary", "console")}
            self.state = {**keep, "enabled": True, "ok": False, "error": msg, "ts": time.time()}
            if self._was_ok:
                self._event("warn", L(f"UniFi nicht erreichbar: {msg}", f"UniFi unreachable: {msg}"))
            self._was_ok = False
            return
        if self._was_ok is False and self._known:
            self._event("info", L("UniFi wieder erreichbar", "UniFi reachable again"))
        self._was_ok = True
        self.changes(st["devices"])
        st["console"] = base_url(S.unifi_url)
        self.state = st

    def changes(self, devices: list[dict]) -> None:
        """Ausfälle und Rückkehr von Geräten melden (erste Abfrage legt nur den Stand fest)."""
        first = not self._known
        seen = set()
        for d in devices:
            seen.add(d["id"])
            prev = self._known.get(d["id"])
            self._known[d["id"]], self._names[d["id"]] = d["state"], d["name"]
            if first or prev is None or prev == d["state"]:
                continue
            if prev == "ONLINE" and d["state"] in DOWN:
                self._event("crit" if d["kind"] in ("gateway", "switch") else "warn",
                            L(f"UniFi: {d['name']} ist {d['state_txt']}", f"UniFi: {d['name']} is {d['state_txt']}"))
            elif d["state"] == "ONLINE" and prev in DOWN:
                self._event("info", L(f"UniFi: {d['name']} ist wieder online", f"UniFi: {d['name']} is back online"))
        if not first:
            for gone in set(self._known) - seen:
                gname = self._names.get(gone, gone)
                self._event("info", L(f"UniFi: {gname} wurde entfernt", f"UniFi: {gname} was removed"))
                self._known.pop(gone, None)

    async def loop(self) -> None:
        while True:
            if S.demo:
                from .demo import demo_unifi
                self.state = demo_unifi()
            else:
                await self.poll()
            await asyncio.sleep(30)
