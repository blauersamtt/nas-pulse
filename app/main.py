# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 zerokool
"""NAS Pulse – Monitoring für Unraid. Startet Sammel-Schleifen, liefert API + WebSocket + Weboberfläche."""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import platform
import socket
import time
from collections import deque
from datetime import date
from pathlib import Path

import httpx
import psutil
from fastapi import Body, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from . import security
from .hoststore import collect_storage, host_kind, os_name, smart_linux
from .collectors import (CpuCollector, DiskIoCollector, InternetMonitor, NetCollector, PowerCollector, collect_connections,
                         collect_gpus, collect_memory, collect_sensors, collect_unraid, collect_ups)
from .config import FIELD, S, mask
from .i18n import L, Txt, lang, norm, server_lang, tr, use_request_lang
from .dockerapi import DockerMonitor
from .procs import ProcCollector
from .store import PERIODS, Alerts, Store, compute_stats, notify
from .tariff import Tariff
from .unifi import UniFi, describe_error as unifi_error
from .modem import Modem, fetch_modem, describe_error as modem_error
from .disks import DiskWatch
from .extras import Backups, ImageUpdates, MorningReport, Plug, WeeklyReport, duplicacy_report, fetch_plug, plug_error
from .fans import FanControl
from .remotes import Remotes
from .rules import RuleEngine, metric_list, metrics as rule_metrics, validate as validate_rules

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("naspulse")
STATIC = Path(__file__).parent / "static"
VERSION = "1.10.0"

PROTECTED = {"init", "systemd", "emhttpd", "shfs", "dockerd", "containerd", "nginx", "php-fpm", "sshd", "unraidd",
             "mdrecoveryd", "udevd", "rsyslogd", "libvirtd", "smbd", "nmbd", "kthreadd", "containerd-shim-runc-v2"}


def _fmt_dur(s: float | None) -> str:
    if s is None:
        return ""
    s = int(s)
    if s < 90:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min"
    if s < 86400:
        return f"{s // 3600} h {s % 3600 // 60:02d} min"
    return f"{s // 86400} {L('T', 'd')} {s % 86400 // 3600} h"


class Engine:
    def __init__(self) -> None:
        self.store = Store(S.data_dir / "naspulse.db")
        self.alerts = Alerts(self.store)
        self.inet = InternetMonitor()
        self.inet.on_event = self.event
        self.unifi = UniFi()
        self.unifi.on_event = self.event
        self.modem = Modem()
        self.modem.on_event = self.event
        self.remotes = Remotes()
        self.remotes.on_event = self.event
        if S.demo:
            from .demo import Demo
            self.demo = Demo()
            self.demo.backfill(self.store)
        else:
            self.demo = None
            self.cpu = CpuCollector()
            self.power = PowerCollector()
            self.net = NetCollector()
            self.diskio = DiskIoCollector()
            self.procs = ProcCollector()
            self.docker = DockerMonitor(S.docker_sock)
            self.docker.on_event = self.event
        self.plug = Plug()
        self.plug.on_event = self.event
        self.backups = Backups()
        self.backups.on_event = self.event
        self.diskwatch = DiskWatch(self.store, smart_reader=self.demo.smart if self.demo else
                                   None if host_kind() == "unraid" else smart_linux)
        self.diskwatch.on_event = self.event
        if self.demo and not self.diskwatch.wakes:
            self.diskwatch.wakes.extend(self.demo.wakes())
        self.updates = ImageUpdates(None if self.demo else self.docker)
        self.updates.on_event = self.event
        self.report = WeeklyReport(self)
        self.morning = MorningReport(self)
        self.fans = FanControl(demo=bool(self.demo))
        self.fans.on_event = self.event
        self.rules = RuleEngine(self)
        self._t0 = time.time()
        self.snap: dict = {}
        self.slow: dict = {"ups": None, "gpus": {"gpus": []}, "unraid": None, "connections": {}}
        self.security: dict = {"score": None, "findings": [], "checked_ts": None}
        self.containers: list[dict] = []
        self.all_procs: list[dict] = []
        self.clients: set[WebSocket] = set()
        self.pkg_hist: deque = deque(maxlen=900)
        self._last_hist = 0.0
        self._need_top = False
        self.tasks: list[asyncio.Task] = []
        self.tariff = Tariff()

    # ------------------------------------------------------------------ Ereignisse
    def event(self, level: str, category: str, message: str) -> None:
        ev = self.store.add_event(level, category, message)
        log.info("[%s/%s] %s", level, category, message)
        if level in ("warn", "crit") and category != "alert":
            with contextlib.suppress(RuntimeError):
                asyncio.get_running_loop().create_task(notify(f"NAS Pulse: {message}", message, level))
        return ev

    # ------------------------------------------------------------------ Schleifen
    async def start(self) -> None:
        self.tasks = [asyncio.create_task(self._guard(f)) for f in (self.fast_loop, self.docker_loop, self.slow_loop, self.inet_loop, self.security_loop, self.tariff.loop, self.unifi.loop, self.modem.loop,
                                                                    self.plug.loop, self.backups.loop, self.updates.loop, self.report.loop, self.morning.loop,
                                                                    self.remotes.loop)]

    async def _guard(self, fn) -> None:
        while True:
            try:
                await fn()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception(L("Schleife %s abgestürzt – Neustart in 5 s", "Loop %s crashed – restarting in 5 s"), fn.__name__)
                await asyncio.sleep(5)

    def _collect_fast(self) -> dict:
        if self.demo:
            return self.demo.fast()
        sens = collect_sensors()
        return {"sensors": sens, "cpu": self.cpu.collect(sens["core_temps"]), "mem": collect_memory(),
                "power": self.power.collect(), "ifaces": self.net.collect(), "diskio": self.diskio.collect(),
                "procs": self.procs.collect()}

    async def fast_loop(self) -> None:
        while True:
            t0 = time.monotonic()
            raw = await asyncio.to_thread(self._collect_fast)
            self.snap = self.assemble(raw)
            self.snap["alerts"] = self.alerts.evaluate(self.snap)
            await self.fan_tick()
            if time.time() - self._last_hist >= S.history_every:
                self._last_hist = time.time()
                await asyncio.to_thread(self.store.write_metrics, self.history_values(self.snap))
                if time.time() - self.store._last_rollup >= 300:
                    await asyncio.to_thread(self.store.rollup)
            await self.broadcast()
            await asyncio.sleep(max(0.2, S.interval - (time.monotonic() - t0)))

    async def fan_tick(self) -> None:
        """Regeln auswerten und Lüfter setzen. Regeln erst, wenn der Unraid-Status da ist (sonst falscher Startzustand)."""
        try:
            m = rule_metrics(self.snap)
            ready = bool(self.slow.get("unraid")) or time.time() - self._t0 > 90
            demands = self.rules.evaluate(m) if ready else {}
            await asyncio.to_thread(self.fans.tick, m, demands)
        except Exception:
            log.exception(L("Lüfter/Regeln fehlgeschlagen", "Fans/rules failed"))
        self.fans.patch_sensors(self.snap.get("sensors") or {})
        self.snap["fanctl"] = self.fans.state
        self.snap["rules"] = self.rules.view()

    async def container_do(self, name: str, action: str) -> str | None:
        """Container-Aktion für Regeln. Nichts tun, wenn der Container schon im gewünschten Zustand ist."""
        c = next((c for c in self.containers if c["name"] == name), None)
        if not c:
            raise RuntimeError(L(f"Container {name} nicht gefunden", f"Container {name} not found"))
        need = {"stop": ("running", "paused", "restarting"), "start": ("exited", "created", "dead"),
                "pause": ("running",), "unpause": ("paused",), "restart": ("running",)}[action]
        if c["state"] not in need:
            return None
        if self.demo:
            return self.demo.container_action(c["id"], action, None)
        return await self.docker.action(c["id"], action)

    async def docker_loop(self) -> None:
        n = 0
        while True:
            if self.demo:
                self.containers = self.demo.containers()
            elif self.docker.available:
                self.containers = await self.docker.refresh()
                self.procs.container_names = {c["id"]: c["name"] for c in self.containers}
                if self._need_top and n % 6 == 0:
                    self.procs.pid_container = await self.docker.top_map()
            self.updates.annotate(self.containers)
            n += 1
            await asyncio.sleep(5)

    def _collect_slow(self) -> dict:
        if self.demo:
            return self.demo.slow()
        pid_names = dict(self.procs.pid_names)
        return {"ups": collect_ups(), "gpus": collect_gpus(), "unraid": collect_storage(),
                "connections": collect_connections(pid_names)}

    async def slow_loop(self) -> None:
        while True:
            self.slow = await asyncio.to_thread(self._collect_slow)
            if self.snap:
                try:  # SMART, Schlafen/Aufwachen, Speicher-Prognose
                    await asyncio.to_thread(self.diskwatch.update, self.slow.get("unraid"), self.snap)
                except Exception:
                    log.exception(L("Plattenauswertung fehlgeschlagen", "Disk analysis failed"))
            await asyncio.sleep(10)

    async def inet_loop(self) -> None:
        while True:
            if self.demo:
                self.inet.state.update(self.demo.internet())
            else:
                await self.inet.check()
            await asyncio.sleep(30)

    async def security_loop(self) -> None:
        await asyncio.sleep(8)
        last, lang_at = 0.0, None
        while True:  # alle 5 Minuten, und sofort neu, wenn sich die Server-Sprache ändert
            if time.time() - last >= 300 or server_lang() != lang_at:
                lang_at, last = server_lang(), time.time()
                await self.run_security()
            await asyncio.sleep(5)

    async def run_security(self) -> dict:
        smart = self.diskwatch.state.get("smart")
        if self.demo:
            self.security = self.demo.security()
            self.security["findings"] = security.check_smart(smart) + self.security["findings"]
        else:
            prev = {f["id"] for f in self.security.get("findings", []) if f["severity"] == "crit"}
            self.security = await asyncio.to_thread(security.run_all, self.snap, self.containers, self.all_procs, smart)
            for f in self.security["findings"]:
                # Hitze und SMART melden schon die Alarme bzw. die Plattenüberwachung – nicht doppelt
                if f["severity"] == "crit" and f["id"] not in prev and not f["id"].startswith(("disk-hot-", "smart-")):
                    self.event("crit", "security", f["title"])
        return self.security

    # ------------------------------------------------------------------ Zusammenbau
    def assemble(self, raw: dict) -> dict:
        cpu, mem, sens, power = raw["cpu"], raw["mem"], raw["sensors"], dict(raw["power"])
        pr = raw["procs"]
        self.all_procs = pr["procs"]
        groups = pr["groups"]
        cmap = {c["id"]: c for c in self.containers}

        # Container-Daten aus Docker in die Gruppen übernehmen
        seen = set()
        for g in groups:
            if g["kind"] == "container":
                c = cmap.get(g["id"])
                seen.add(g["id"])
                if c:
                    g["name"] = c["name"]
                    g["icon"] = c["icon"]
                    g["container"] = {k: c[k] for k in ("id", "state", "health", "nano_cpus", "mem_limit_cfg", "mem", "webui", "self", "image")}
                    if c["mem"]:
                        g["mem"] = c["mem"]
                    g["net_rx_bps"], g["net_tx_bps"] = c["net_rx_bps"], c["net_tx_bps"]
                    for e in g["explanations"]:
                        e["title"] = e["title"].replace(g["id"][:12], c["name"])
        running = [c for c in self.containers if c["state"] == "running"]
        missing = [c for c in running if c["id"] not in seen and c["cpu"] > 0]
        for c in missing:  # Prozess-Zuordnung fehlgeschlagen -> Docker-Statistik nutzen
            groups.append({"key": f"container:{c['id']}", "kind": "container", "id": c["id"], "name": c["name"], "icon": c["icon"],
                           "cpu": c["cpu"], "cpu_cores": round(c["cpu"] * (cpu["threads"]) / 100, 2), "mem": c["mem"],
                           "read_bps": c["blk_r_bps"], "write_bps": c["blk_w_bps"], "net_rx_bps": c["net_rx_bps"],
                           "net_tx_bps": c["net_tx_bps"], "nprocs": 0, "procs": [], "explanations": [], "gpu": False,
                           "container": {k: c[k] for k in ("id", "state", "health", "nano_cpus", "mem_limit_cfg", "mem", "webui", "self", "image")}})
        if not self.demo:
            self._need_top = bool(running) and not seen

        # Strom je Verbraucher schätzen: dynamischer Anteil des CPU-Paket-Verbrauchs nach CPU-Anteil
        pkg = power.get("cpu_package")
        if pkg:
            self.pkg_hist.append((cpu["total"], pkg))
            baseline = self._idle_power(pkg)
            power["baseline"] = round(baseline, 1)
            dyn = max(0.0, pkg - baseline)
            total = sum(g["cpu"] for g in groups) or 1
            for g in groups:
                g["power_w"] = round(dyn * g["cpu"] / total, 1)
        ups = self.slow.get("ups")
        power["ups"] = ups
        power["total_w"] = ups["watts"] if ups and ups.get("watts") else None
        power["total_src"] = "ups" if power["total_w"] is not None else None
        power["plug"] = self.plug.state if self.plug.state.get("enabled") else None
        if power["total_w"] is None and self.plug.watts() is not None:  # Messsteckdose statt USV
            power["total_w"], power["total_src"] = round(self.plug.watts(), 1), "plug"
        # ohne USV: geschätzter Gesamtverbrauch = CPU-Paket + eingestellter Rest (Platten, Board, Netzteil)
        power["extra_w"] = S.power_extra_w
        power["est_total_w"] = round(pkg + S.power_extra_w, 1) if pkg is not None and power["total_w"] is None and S.power_extra_w > 0 else None
        gpus = (self.slow.get("gpus") or {}).get("gpus", [])
        gpu_pids = {p["pid"] for gpu in gpus for p in gpu.get("procs", [])}
        if gpu_pids:
            for g in groups:
                if any(p["pid"] in gpu_pids for p in g["procs"]):
                    g["gpu"] = True

        groups.sort(key=lambda g: -(g["cpu"] + (g["read_bps"] + g["write_bps"]) / 4e7))
        ifaces = raw["ifaces"]
        unraid = self.slow.get("unraid")
        diskio = raw["diskio"]
        if unraid and unraid.get("kind") != "linux":
            dev2name = {d["device"]: d["name"] for d in unraid["devices"] if d.get("device")}
            for d in diskio:
                d["label"] = dev2name.get(d["name"])
        snap = {
            "ts": time.time(), "version": VERSION, "demo": bool(self.demo),
            "host": self.host_info(unraid, cpu),
            "cpu": cpu, "mem": mem, "sensors": sens, "power": power, "gpus": gpus,
            "net": {"ifaces": ifaces, "connections": self.slow.get("connections") or {},
                    "rx_bps": sum(i["rx_bps"] for i in ifaces if not i["virtual"]),
                    "tx_bps": sum(i["tx_bps"] for i in ifaces if not i["virtual"])},
            "internet": self.inet.state,
            "disks": {"io": diskio, "unraid": unraid},
            "containers": self.containers,
            "docker_error": None if self.demo else self.docker.error,
            "nprocs": pr["nprocs"],
            "procs": sorted(self.all_procs, key=lambda p: -(p["cpu"] + (p["read_bps"] + p["write_bps"]) / 5e6))[:80],
            "security": {k: v for k, v in self.security.items() if k != "logins"},
            "actions_enabled": S.allow_actions, "price_kwh": self.tariff.price(), "currency": self.tariff.currency,
            "unifi": self.unifi.state, "modem": self.modem.state, "diskwatch": self.diskwatch.state,
            "backups": self.backups.view(),
            "updates": {k: self.updates.state.get(k) for k in ("checked_ts", "running")},
        }
        snap["groups"] = [{**g, "procs": g["procs"][:6]} for g in groups[:60]]
        snap["insights"] = self.insights(snap, groups)
        return snap

    def _idle_power(self, pkg: float) -> float:
        """Grundlast der CPU schätzen: lineare Regression Leistung ~ Auslastung über die letzten 30 min.
        Ohne genug Lastwechsel: beobachtetes Minimum, höchstens 25 % des aktuellen Werts."""
        pts = list(self.pkg_hist)
        if len(pts) >= 30:
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
            vx = sum((x - mx) ** 2 for x in xs)
            if vx / len(xs) >= 25:  # Streuung der Auslastung >= 5 %-Punkte
                slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / vx
                if slope > 0:
                    return max(0.0, min(pkg, my - slope * mx))
        return min(min(p[1] for p in pts), max(5.0, pkg * 0.25))

    def host_info(self, unraid: dict | None, cpu: dict) -> dict:
        if self.demo:
            return self.demo.host()
        kind = (unraid or {}).get("kind") or host_kind()
        return {"name": (unraid or {}).get("name") or socket.gethostname(), "unraid": (unraid or {}).get("version") if kind == "unraid" else None,
                "kind": kind, "os": None if kind == "unraid" else os_name(),
                "kernel": platform.release(), "cpu_model": self.cpu.model, "boot_ts": psutil.boot_time(),
                "rapl": self.power.readable and self.power.zones != []}

    def insights(self, snap: dict, groups: list[dict]) -> list[dict]:
        """'Was passiert gerade und warum?' – priorisierte Liste."""
        out: list[dict] = []
        cpu, sens, mem = snap["cpu"], snap["sensors"], snap["mem"]
        top = [g for g in groups if g["cpu"] >= 1][:3]
        top_txt = ", ".join(f"{g['name']} ({g['cpu']:.0f} %)" for g in top)
        t, crit = sens.get("cpu_temp"), sens.get("cpu_crit") or 100
        if t and t >= crit - 3:
            out.append({"severity": "crit", "title": L(f"CPU am Temperaturlimit ({t:.0f} °C) – sie drosselt sich",
                                                       f"CPU at its temperature limit ({t:.0f} °C) – it is throttling"),
                        "detail": L(f"Bei {crit:.0f} °C schützt sich die CPU, indem sie den Takt senkt. Hauptlast: {top_txt or '–'}.",
                                    f"At {crit:.0f} °C the CPU protects itself by lowering its clock speed. Main load: {top_txt or '–'}."),
                        "tip": L("Kühler-Montage/Wärmeleitpaste prüfen, Power-Limits (PL1/PL2) im BIOS auf z. B. 125 W begrenzen oder die Hauptlast drosseln.",
                                 "Check the cooler mounting/thermal paste, limit the power limits (PL1/PL2) in the BIOS to e.g. 125 W, or throttle the main load.")})
        elif cpu.get("throttling"):
            out.append({"severity": "warn", "title": L("CPU drosselt wegen Hitze", "CPU is throttling due to heat"),
                        "detail": L(f"Thermal-Throttling erkannt. Hauptlast: {top_txt or '–'}.", f"Thermal throttling detected. Main load: {top_txt or '–'}."),
                        "tip": L("Kühlung prüfen.", "Check the cooling.")})
        ur = (snap["disks"] or {}).get("unraid")
        if ur and ur["parity"]["active"]:
            p = ur["parity"]
            out.append({"severity": "info", "title": L(f"{p['label']} läuft – {p['pct']:.1f} %", f"{p['label']} running – {p['pct']:.1f} %")
                        + (L(" (pausiert)", " (paused)") if p["paused"] else ""),
                        "detail": L("Alle Array-Platten werden komplett gelesen. Das erzeugt IO-Last und macht Zugriffe langsamer.",
                                    "All array disks are read completely. This creates IO load and slows down access.")
                        + (L(f" Geschwindigkeit {p['speed_bps'] / 1e6:.0f} MB/s.", f" Speed {p['speed_bps'] / 1e6:.0f} MB/s.") if p.get("speed_bps") else "")
                        + (L(f" Bisher {p['errors']} Fehler.", f" {p['errors']} errors so far.") if p.get("errors") else ""),
                        "tip": L("Pausieren/Abbrechen in Unraid unter Main → Array Operation.", "Pause/cancel in Unraid under Main → Array Operation."),
                        "progress": p["pct"], "eta_s": p["eta_s"], "prio": 50})
        if cpu.get("iowait", 0) >= 15:
            io_top = sorted(groups, key=lambda g: -(g["read_bps"] + g["write_bps"]))[:2]
            out.append({"severity": "warn", "title": L(f"System wartet auf Festplatten (IO-Wait {cpu['iowait']:.0f} %)",
                                                       f"System is waiting for disks (IO wait {cpu['iowait']:.0f} %)"),
                        "detail": L("Die CPU ist nicht wirklich ausgelastet, sondern wartet auf langsame Datenträger. Größte Leser/Schreiber: ",
                                    "The CPU isn't really busy, it is waiting for slow drives. Biggest readers/writers: ")
                        + (", ".join(f"{g['name']} ({(g['read_bps'] + g['write_bps']) / 1e6:.0f} MB/s)" for g in io_top) or "–"),
                        "tip": L("Typisch bei Mover, Paritätsprüfung oder vielen gleichzeitigen Zugriffen auf Array-Platten.",
                                 "Typical during the mover, a parity check or many simultaneous accesses to array disks.")})
        for g in groups[:15]:
            for e in g["explanations"]:
                if g["cpu"] < 2 and (g["read_bps"] + g["write_bps"]) < 3e6 and e.get("sev") != "crit" and not e.get("progress"):
                    continue
                det = e["detail"]
                if e.get("gpu"):
                    det += L(" Nutzt bereits die GPU (Hardware-Beschleunigung).", " Already uses the GPU (hardware acceleration).")
                if e.get("file"):
                    det += L(f" Aktuelle Datei: {e['file']}.", f" Current file: {e['file']}.")
                out.append({"severity": e.get("sev", "info"), "title": e["title"], "detail": det, "tip": e.get("tip", ""),
                            "group": g["key"], "group_name": g["name"], "group_kind": g["kind"], "cpu": g["cpu"], "cpu_cores": g["cpu_cores"],
                            "power_w": g.get("power_w"), "progress": e.get("progress"), "eta_s": e.get("eta_s"),
                            "pid": e.get("pid"), "ctime": e.get("ctime"), "proc": e.get("proc"), "container": g.get("container")})
        if mem["available"] / max(1, mem["total"]) < 0.1:
            mtop = sorted(groups, key=lambda g: -g["mem"])[:3]
            out.append({"severity": "warn", "title": L(f"Arbeitsspeicher fast voll ({mem['percent']:.0f} %)", f"Memory almost full ({mem['percent']:.0f} %)"),
                        "detail": L("Größte Verbraucher: ", "Biggest consumers: ") + ", ".join(f"{g['name']} ({g['mem'] / 2**30:.1f} GB)" for g in mtop),
                        "tip": L("Speicherlimits für Container setzen (Extra Parameters: --memory=4G).",
                                 "Set memory limits for containers (Extra Parameters: --memory=4G).")})
        elif mem.get("zfs_arc") and mem["zfs_arc"] > mem["total"] * 0.3:
            out.append({"severity": "info", "title": L(f"ZFS-Cache belegt {mem['zfs_arc'] / 2**30:.1f} GB RAM", f"ZFS cache uses {mem['zfs_arc'] / 2**30:.1f} GB RAM"),
                        "detail": L("Das ist gewollt: Der ARC-Cache beschleunigt Zugriffe und gibt Speicher frei, wenn Programme ihn brauchen.",
                                    "This is intended: the ARC cache speeds up access and frees memory when programs need it."), "tip": ""})
        for nic in snap["net"]["ifaces"]:
            if not nic["virtual"] and (nic.get("util_pct") or 0) >= 80:
                ntop = sorted(groups, key=lambda g: -(g.get("net_rx_bps", 0) + g.get("net_tx_bps", 0)))[:2]
                smb = snap["net"]["connections"].get("smb_clients") or []
                rx, tx = f"{nic['rx_bps'] * 8 / 1e6:.0f}", f"{nic['tx_bps'] * 8 / 1e6:.0f}"
                out.append({"severity": "warn", "title": L(f"Netzwerk {nic['name']} ausgelastet ({nic['util_pct']:.0f} %)",
                                                           f"Network {nic['name']} saturated ({nic['util_pct']:.0f} %)"),
                            "detail": L(f"↓ {rx} Mbit/s, ↑ {tx} Mbit/s bei {nic['speed_mbps']} Mbit/s Leitung.",
                                        f"↓ {rx} Mbit/s, ↑ {tx} Mbit/s on a {nic['speed_mbps']} Mbit/s link.")
                            + (L(" Container: ", " Containers: ") + ", ".join(g["name"] for g in ntop if g.get("net_rx_bps", 0) + g.get("net_tx_bps", 0) > 1e6) if ntop else "")
                            + (L(" SMB-Clients: ", " SMB clients: ") + ", ".join(c["ip"] for c in smb) if smb else ""), "tip": ""})
        inet = snap["internet"]
        if inet.get("online") is False:
            out.append({"severity": "crit", "title": L("Kein Internet", "No internet"),
                        "detail": L("Router erreichbar – Problem liegt beim Anbieter/Modem.", "Router reachable – the problem is with the provider/modem.")
                        if (inet.get("gateway") or {}).get("ms") else
                        L("Auch der Router antwortet nicht – lokales Netzwerkproblem.", "The router doesn't respond either – local network problem."),
                        "tip": ""})
        elif (inet.get("latency_ms") or 0) > 150 or (inet.get("loss_pct") or 0) > 5:
            out.append({"severity": "warn", "title": L(f"Internet langsam ({inet.get('latency_ms')} ms, {inet.get('loss_pct')} % Verlust)",
                                                       f"Internet slow ({inet.get('latency_ms')} ms, {inet.get('loss_pct')} % loss)"),
                        "detail": L("Hohe Latenz oder Paketverlust. Häufige Ursache: Upload ausgelastet (Torrent, Backup, Plex-Fernzugriff).",
                                    "High latency or packet loss. Common cause: saturated upload (torrent, backup, Plex remote access)."), "tip": ""})
        crit_sec = [f for f in self.security.get("findings", []) if f["severity"] == "crit"]
        for f in crit_sec[:2]:
            out.append({"severity": "crit", "title": f["title"], "detail": f["detail"], "tip": f["fix"], "link": "security"})
        if not out:
            out.append({"severity": "ok", "title": L("Alles ruhig", "All quiet"),
                        "detail": L(f"Keine auffällige Last. CPU {cpu['total']:.0f} %, RAM {mem['percent']:.0f} %.",
                                    f"No unusual load. CPU {cpu['total']:.0f} %, RAM {mem['percent']:.0f} %."), "tip": ""})
        order = {"crit": 0, "warn": 1, "info": 2, "ok": 3}
        out.sort(key=lambda i: (order.get(i["severity"], 2), -(i.get("prio") or i.get("cpu") or 0)))
        for i in out:
            if i.get("eta_s"):
                d = _fmt_dur(i["eta_s"])
                i["eta_text"] = L(f"noch ca. {d}", f"about {d} left")
        return out[:14]

    def history_values(self, snap: dict) -> dict:
        v = {"cpu": snap["cpu"]["total"], "mem": snap["mem"]["percent"], "iowait": snap["cpu"]["iowait"],
             "cpu_temp": snap["sensors"].get("cpu_temp"), "pkg_w": snap["power"].get("cpu_package"),
             "ups_w": snap["power"].get("total_w"), "net_rx": snap["net"]["rx_bps"], "net_tx": snap["net"]["tx_bps"],
             "inet_ms": snap["internet"].get("latency_ms"), "price": snap.get("price_kwh"), "inet_up": 1 if snap["internet"].get("online") else (0 if snap["internet"].get("online") is False else None)}
        m = snap.get("modem") or {}
        if m.get("ok"):  # Glasfaser: Empfangs-/Sendepegel und Modultemperatur
            for k, src in (("m_rx", "rx_dbm"), ("m_tx", "tx_dbm"), ("m_temp", "temp_c")):
                if m.get(src) is not None:
                    v[k] = m[src]
        u = snap.get("unifi") or {}
        if u.get("ok"):  # UniFi: Clients und Internet-Durchsatz (Bit/s → Byte/s wie net_rx)
            v["u_clients"] = u["clients"]["total"]
            w = u.get("wan") or {}
            if w.get("rx_bps") is not None:
                v["u_wan_rx"], v["u_wan_tx"] = w["rx_bps"] / 8, (w.get("tx_bps") or 0) / 8
        for g in snap["groups"]:
            if g["cpu"] >= 0.3:
                v[f"g_cpu:{g['name']}"] = g["cpu"]
            if (g.get("power_w") or 0) >= 0.3:
                v[f"g_w:{g['name']}"] = g["power_w"]
        # RAM der grössten Verbraucher (für den Morgen-Bericht): höchstens 8, ab 256 MB
        for g in sorted(snap["groups"], key=lambda g: -(g.get("mem") or 0))[:8]:
            if (g.get("mem") or 0) >= 256 * 2**20:
                v[f"g_mem:{g['name']}"] = g["mem"]
        if snap["mem"].get("swap_total"):
            v["swap"] = snap["mem"].get("swap_percent")
        for d in ((snap["disks"].get("unraid") or {}).get("devices") or []):
            if d["temp"] is not None:
                v[f"disk_t:{d['name']}"] = d["temp"]
        v.update(DiskWatch.history_values((snap["disks"] or {}).get("unraid")))
        for f in (snap["sensors"].get("fans") or [])[:16]:
            if f.get("rpm") is not None:
                v[f"fan:{f['label']}"] = f["rpm"]
        for gpu in snap["gpus"]:
            if gpu.get("util") is not None:
                v[f"gpu:{gpu['name']}"] = gpu["util"]
        return v

    async def broadcast(self) -> None:
        if not self.clients:
            return
        dead = []
        for ws in list(self.clients):
            try:
                await asyncio.wait_for(ws.send_json(self.snap), 5)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)


# ====================================================================== Auth
def _pw_tag() -> str:
    return S.password_tag()


def make_token(days: int = 30) -> str:
    exp = int(time.time()) + days * 86400
    sig = hmac.new(S.secret, f"{exp}.{_pw_tag()}".encode(), hashlib.sha256).hexdigest()
    return f"{exp}.{sig}"


def valid_token(tok: str | None) -> bool:
    if not tok or "." not in tok:
        return False
    exp, sig = tok.split(".", 1)
    good = hmac.new(S.secret, f"{exp}.{_pw_tag()}".encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, good) and exp.isdigit() and int(exp) > time.time()


_fails: dict[str, list[float]] = {}


def _bearer(h) -> bool:
    a = h.get("authorization") or ""
    return a[:7].lower() == "bearer " and engine.remotes.key_ok(a[7:].strip())


def authed(request: Request) -> bool:
    return valid_token(request.cookies.get("np_session")) or _bearer(request.headers)


def _ws_authed(ws: WebSocket) -> bool:
    return valid_token(ws.cookies.get("np_session")) or _bearer(ws.headers)


def require(request: Request, write: bool = False) -> None:
    if not authed(request):
        raise HTTPException(401, L("Nicht angemeldet", "Not signed in"))
    if write:
        if request.headers.get("x-np") != "1":
            raise HTTPException(403, L("CSRF-Schutz", "CSRF protection"))
        if not S.allow_actions:
            raise HTTPException(403, L("Eingriffe sind ausgeschaltet (Einstellungen → Eingriffe)", "Actions are turned off (Settings → Actions)"))


def require_setting(request: Request) -> None:
    """Einstellungen ändern: angemeldet + CSRF-Header, unabhängig davon, ob Eingriffe erlaubt sind."""
    require(request)
    if request.headers.get("x-np") != "1":
        raise HTTPException(403, L("CSRF-Schutz", "CSRF protection"))


# ====================================================================== App
engine = Engine()


@contextlib.asynccontextmanager
async def lifespan(app):
    if S.password_generated:
        log.warning("=" * 60)
        log.warning(L("NAS Pulse Passwort (automatisch erzeugt): %s", "NAS Pulse password (generated automatically): %s"), S.password)
        log.warning(L("Eigenes Passwort in NAS Pulse unter Einstellungen oder über NP_PASSWORD setzen.",
                      "Set your own password in NAS Pulse under Settings or via NP_PASSWORD."))
        log.warning("=" * 60)
    engine.store.add_event("info", "system", L(f"NAS Pulse {VERSION} gestartet", f"NAS Pulse {VERSION} started")
                           + (L(" (Demo-Modus)", " (demo mode)") if S.demo else ""))
    await engine.start()
    yield
    for t in engine.tasks:
        t.cancel()
    with contextlib.suppress(Exception):  # Lüfter dem BIOS zurückgeben
        engine.fans.shutdown()


app = FastAPI(title="NAS Pulse", lifespan=lifespan, docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.middleware("http")
async def headers(request: Request, call_next):
    use_request_lang(request.headers.get("x-np-lang"))
    resp = await call_next(request)
    resp.headers["X-Frame-Options"] = "SAMEORIGIN"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' data: https: http:; style-src 'self' 'unsafe-inline'; "
                                               "script-src 'self'; connect-src 'self' ws: wss:")
    if request.url.path.startswith("/static/"):
        # nach einem Container-Update sofort die neue Oberfläche laden (ETag spart trotzdem die Übertragung)
        resp.headers.setdefault("Cache-Control", "no-cache")
    return resp


@app.get("/")
async def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


# --- AGPL-3.0 §13: Lizenz und Quellcode der laufenden Version für alle, die NAS Pulse übers Netz nutzen ---
ROOT = Path(__file__).resolve().parent.parent
_SOURCE: bytes | None = None


def _build_source() -> bytes:
    import io
    import tarfile
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name in ("LICENSE", "README.md", "README.de.md", "Dockerfile", "requirements.txt", "app", "unraid"):
            p = ROOT / name
            if p.exists():
                tar.add(p, arcname=f"nas-pulse-{VERSION}/{name}",
                        filter=lambda ti: None if "__pycache__" in ti.name or ti.name.endswith(".pyc") else ti)
    return buf.getvalue()


@app.get("/license")
async def license_text():
    p = ROOT / "LICENSE"
    text = p.read_text(encoding="utf-8") if p.exists() else "GNU Affero General Public License v3.0 – https://www.gnu.org/licenses/agpl-3.0.txt"
    return PlainTextResponse(text)


@app.get("/source")
async def source():
    global _SOURCE
    if _SOURCE is None:
        _SOURCE = await asyncio.to_thread(_build_source)
    return Response(_SOURCE, media_type="application/gzip",
                    headers={"Content-Disposition": f'attachment; filename="nas-pulse-{VERSION}-source.tar.gz"'})


@app.get("/api/health")
async def health():
    return {"ok": True, "ts": engine.snap.get("ts")}


@app.get("/api/me")
async def me(request: Request):
    ok = authed(request)
    return {"auth": ok, "link": True, "name": (engine.snap.get("host") or {}).get("name") if ok else None, "demo": S.demo, "version": VERSION,
            "password_generated": S.password_generated, "lang": norm(S.lang)}


# ====================================================================== App-Erkennung
_CGNAT = ipaddress.ip_network("100.64.0.0/10")  # Tailscale vergibt Adressen aus diesem Bereich
_SKIP_IF = ("lo", "docker", "br-", "veth", "virbr", "vnet", "shim", "vhost", "wg", "tap", "tun")


def _own_addresses() -> dict:
    """LAN- und Tailscale-Adressen des Servers (mit --network host sieht der Container die des Hosts)."""
    lan, ts = [], []
    stats = psutil.net_if_stats()
    for name, addrs in psutil.net_if_addrs().items():
        if not (stats.get(name) and stats[name].isup):
            continue
        for a in addrs:
            if a.family != socket.AF_INET:
                continue
            ip = ipaddress.ip_address(a.address)
            if ip in _CGNAT:
                ts.append(str(ip))
            elif ip.is_private and not (ip.is_loopback or ip.is_link_local) and not name.startswith(_SKIP_IF):
                lan.append((0 if name in ("br0", "bond0", "eth0") else 1, name, str(ip)))
    return {"lan": [ip for _, _, ip in sorted(lan)], "tailscale": ts}


@app.get("/api/discover")
async def discover(request: Request):
    """Für die Handy-App: Ist das NAS Pulse, und unter welchen Adressen ist der Server sonst erreichbar?
    Adressen nur für Anfragen aus dem Heimnetz oder Tailnet, nie ins Internet."""
    info = {"app": "nas-pulse", "version": VERSION, "name": socket.gethostname(), "port": S.port}
    try:
        client = ipaddress.ip_address(request.client.host if request.client else "")
        if client.is_private or client.is_loopback or client in _CGNAT:
            info["addresses"] = _own_addresses()
    except ValueError:
        pass
    return info


@app.post("/api/login")
async def login(request: Request, body: dict = Body(...)):
    ip = request.client.host if request.client else "?"
    now = time.time()
    fails = [t for t in _fails.get(ip, []) if now - t < 600]
    _fails[ip] = fails
    if len(fails) >= 5:
        raise HTTPException(429, L("Zu viele Fehlversuche – 10 Minuten warten", "Too many failed attempts – wait 10 minutes"))
    if not S.check_password(str(body.get("password", ""))):
        fails.append(now)
        engine.store.add_event("warn", "audit", L(f"Fehlgeschlagener Login bei NAS Pulse von {ip}", f"Failed sign-in to NAS Pulse from {ip}"))
        await asyncio.sleep(1)
        raise HTTPException(401, L("Falsches Passwort", "Wrong password"))
    _fails.pop(ip, None)
    engine.store.add_event("info", "audit", L(f"Login bei NAS Pulse von {ip}", f"Sign-in to NAS Pulse from {ip}"))
    resp = JSONResponse({"ok": True})
    resp.set_cookie("np_session", make_token(), max_age=30 * 86400, httponly=True, samesite="strict",
                    secure=request.url.scheme == "https")
    return resp


# ====================================================================== Einstellungen
def _settings_state() -> dict:
    return {"fields": S.describe(), "password_source": S.password_source, "demo": S.demo,
            "container": {"port": S.port, "data_dir": str(S.data_dir)}}


@app.get("/api/settings")
async def settings_get(request: Request):
    require(request)
    return _settings_state()


@app.post("/api/settings")
async def settings_set(request: Request, body: dict = Body(...)):
    require_setting(request)
    changes = body.get("changes")
    if not isinstance(changes, dict) or not changes:
        raise HTTPException(400, L("Keine Änderungen", "No changes"))
    before = {k: getattr(S, k, None) for k in changes if k in FIELD}
    errors = S.update(changes)
    changed = [str(FIELD[k]["label"]) for k in before if k not in errors and getattr(S, k) != before[k]]
    if changed:  # Werte selbst nicht ins Protokoll (Benachrichtigungs-URL enthält oft ein Token)
        engine.store.add_event("info", "audit", L("Einstellungen geändert: ", "Settings changed: ") + ", ".join(changed))
    if not S.demo and "plug_url" in changes and "plug_url" not in errors:
        asyncio.get_running_loop().create_task(engine.plug.poll())
    if not S.demo and "modem_url" in changes and "modem_url" not in errors:
        asyncio.get_running_loop().create_task(engine.modem.poll())
    if not S.demo and any(k.startswith("unifi_") and k not in errors for k in changes):
        asyncio.get_running_loop().create_task(engine.unifi.poll())  # gleich mit den neuen Werten abfragen
    return {**_settings_state(), "errors": errors}


@app.post("/api/settings/modem-test")
async def settings_modem_test(request: Request, body: dict = Body(default={})):
    """Modem abfragen, ohne zu speichern (nur Werte der Login-Seite, Gast-Zugang)."""
    require_setting(request)
    if S.demo:
        from .demo import demo_modem
        st = demo_modem()
    else:
        try:
            url = S.coerce("modem_url", str(body.get("url") or S.modem_url or "").strip())
        except ValueError as e:
            raise HTTPException(400, str(e))
        if not url:
            raise HTTPException(400, L("Adresse des Modems eintragen, z. B. http://192.168.1.1", "Enter the modem address, e.g. http://192.168.1.1"))
        try:
            st = await fetch_modem(url)
        except Exception as e:
            raise HTTPException(502, modem_error(e))
    return {"ok": True, "rx_dbm": st["rx_dbm"], "temp_c": st["temp_c"], "fw": st["fw"]}


@app.post("/api/settings/plug-test")
async def settings_plug_test(request: Request, body: dict = Body(default={})):
    """Messsteckdose abfragen, ohne zu speichern."""
    require_setting(request)
    if S.demo:
        from .demo import demo_plug
        return {"ok": True, **{k: demo_plug()[k] for k in ("kind", "watts", "kwh")}}
    try:
        url = S.coerce("plug_url", str(body.get("url") or S.plug_url or "").strip())
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not url:
        raise HTTPException(400, L("Adresse der Steckdose eintragen, z. B. http://192.168.1.50", "Enter the smart plug address, e.g. http://192.168.1.50"))
    try:
        d = await fetch_plug(url)
    except Exception as e:
        raise HTTPException(502, plug_error(e))
    return {"ok": True, **d}


# ---------------------------------------------------------------------- Backups (Heartbeat), Updates, Wochenbericht
@app.api_route("/api/hb/{token}/{job}", methods=["GET", "POST"])
async def backup_ping(request: Request, token: str, job: str, status: str = "ok", msg: str = "", days: float | None = None):
    """Ohne Anmeldung: das geheime Token in der Adresse ist der Schlüssel (für Skripte und Backup-Programme).
    Duplicacy Web schickt per POST einen JSON-Bericht – Ergebnis, Dateien und Grössen werden daraus übernommen."""
    if not hmac.compare_digest(token.encode(), engine.backups.token.encode()):
        raise HTTPException(404, L("Unbekannt", "Unknown"))
    ok, info = status.lower() not in ("fail", "failed", "error", "1"), None
    if request.method == "POST":
        body = (await request.body())[:65536]
        try:
            data = json.loads(body) if body.strip()[:1] == b"{" else None
        except ValueError:
            data = None
        if isinstance(data, dict) and "result" in data and ("storage" in data or "directory" in data):
            job, ok, dmsg, info = duplicacy_report(data, job)
            msg = msg or dmsg
    try:
        engine.backups.ping(job, ok=ok, msg=msg, days=days, info=info)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "job": job}


@app.get("/api/backups")
async def backups_get(request: Request):
    require(request)
    return {"token": engine.backups.token, "jobs": engine.backups.view(), "max_days": S.backup_max_days}


@app.delete("/api/backups/{job}")
async def backups_delete(request: Request, job: str):
    require_setting(request)
    engine.backups.delete(job)
    engine.store.add_event("info", "audit", L(f"Backup-Überwachung „{job[:40]}“ entfernt", f"Backup monitoring “{job[:40]}” removed"))
    return {"jobs": engine.backups.view()}


# ====================================================================== Mehrere Server
def _no_remote() -> HTTPException:
    return HTTPException(404, L("Diesen Server gibt es nicht (mehr)", "This server doesn't exist (anymore)"))


def _remote(rid: str) -> dict:
    it = engine.remotes.get(rid)
    if not it:
        raise _no_remote()
    return it


@app.get("/api/remotes")
async def remotes_get(request: Request):
    require(request)
    return {"items": engine.remotes.public(), "version": VERSION, "name": (engine.snap.get("host") or {}).get("name")}


@app.post("/api/remotes")
async def remotes_add(request: Request, body: dict = Body(...)):
    require_setting(request)
    try:
        it = await engine.remotes.add(str(body.get("name") or ""), str(body.get("url") or ""), str(body.get("key") or ""),
                                      rid=body.get("id") or None)
    except KeyError:
        raise _no_remote()
    except ValueError as e:
        raise HTTPException(400, str(e))
    if body.get("id"):
        msg = L(f"Server „{it['name']}“ geändert ({it['url']})", f"Server “{it['name']}” changed ({it['url']})")
    else:
        msg = L(f"Server „{it['name']}“ hinzugefügt ({it['url']})", f"Server “{it['name']}” added ({it['url']})")
    engine.store.add_event("info", "audit", msg)
    return {"items": engine.remotes.public()}


@app.delete("/api/remotes/{rid}")
async def remotes_delete(request: Request, rid: str):
    require_setting(request)
    it = _remote(rid)
    engine.remotes.delete(rid)
    engine.store.add_event("info", "audit", L(f"Server „{it['name']}“ entfernt", f"Server “{it['name']}” removed"))
    return {"items": engine.remotes.public()}


@app.get("/api/linkkey")
async def linkkey_get(request: Request):
    require_setting(request)
    return {"key": engine.remotes.key()}


@app.post("/api/linkkey/rotate")
async def linkkey_rotate(request: Request):
    require_setting(request)
    engine.store.add_event("info", "audit", L("Zugangsschlüssel für andere NAS Pulse neu erzeugt", "Access key for other NAS Pulse instances regenerated"))
    return {"key": engine.remotes.rotate()}


_HOP = {"host", "content-length", "connection", "keep-alive", "transfer-encoding", "te", "upgrade", "cookie", "authorization",
        "accept-encoding", "proxy-authorization", "proxy-connection", "x-forwarded-for", "x-real-ip"}


@app.api_route("/r/{rid}/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def remote_proxy(request: Request, rid: str, path: str):
    """Leitet Aufrufe der Oberfläche an ein anderes NAS Pulse weiter (dessen Anmeldung gilt dort)."""
    require(request)
    it = _remote(rid)
    if ".." in path or path.startswith(("/", "login", "logout", "hb/", "remotes", "linkkey")) or "\\" in path:
        raise HTTPException(400, L("Nicht erlaubt", "Not allowed"))
    headers = {k: v for k, v in request.headers.items() if k.lower() not in _HOP}
    headers.update(engine.remotes.headers(it))
    try:
        r = await engine.remotes.client.request(request.method, f"{it['url']}/api/{path}", params=request.query_params,
                                                content=await request.body(), headers=headers)
    except httpx.HTTPError as e:
        n = it["name"]
        raise HTTPException(502, L(f"Server „{n}“ nicht erreichbar ({type(e).__name__})", f"Server “{n}” unreachable ({type(e).__name__})"))
    if r.status_code == 401:
        n = it["name"]
        raise HTTPException(502, L(f"Server „{n}“: Zugangsschlüssel stimmt nicht mehr – unter Einstellungen → Server neu eintragen",
                                   f"Server “{n}”: the access key no longer matches – add it again under Settings → Servers"))
    keep = {k: v for k, v in r.headers.items() if k.lower() in ("content-type", "content-disposition", "cache-control")}
    return Response(content=r.content, status_code=r.status_code, headers=keep)


@app.post("/api/updates/check")
async def updates_check(request: Request):
    require_setting(request)
    if not S.demo:
        await engine.updates.check()
        engine.updates.annotate(engine.containers)
    return {"checked_ts": engine.updates.state.get("checked_ts"), "items": engine.updates.state.get("items")}


@app.get("/api/report/preview")
async def report_preview(request: Request, kind: str = "week"):
    require(request)
    title, text = await asyncio.to_thread((engine.morning if kind == "morning" else engine.report).build)
    return {"title": title, "text": text}


@app.post("/api/report/send")
async def report_send(request: Request, kind: str = "week"):
    require_setting(request)
    err = await (engine.morning if kind == "morning" else engine.report).send()
    if err:
        raise HTTPException(502, err)
    return {"ok": True}


def _fans_view() -> dict:
    return {"state": engine.fans.state, "rules": engine.fans.cfg.get("rules") or [], "rule_state": engine.rules.view(),
            "metrics": metric_list(rule_metrics(engine.snap)), "containers": sorted(c["name"] for c in engine.containers),
            "allow_actions": S.allow_actions}


@app.get("/api/fans")
async def fans_get(request: Request):
    require(request)
    return _fans_view()


@app.post("/api/fans/config")
async def fans_config(request: Request, body: dict = Body(...)):
    require_setting(request)
    f = engine.fans
    f.scan()
    for fid, v in (body.get("fans") or {}).items():
        ch = f.ch(fid)
        if not ch or not isinstance(v, dict):
            continue
        try:
            mn, base = float(v.get("min_pct", 30)), float(v.get("base_pct", 50))
        except (TypeError, ValueError):
            raise HTTPException(400, L("Minimum und Grundwert müssen Zahlen sein", "Minimum and base value must be numbers")) from None
        if not (0 <= mn <= 100 and 0 <= base <= 100):
            raise HTTPException(400, L("Minimum und Grundwert: 0 bis 100 %", "Minimum and base value: 0 to 100 %"))
        if v.get("managed") and not ch["writable"]:
            raise HTTPException(400, L(f"{ch['label']} ist nicht schreibbar", f"{ch['label']} is not writable"))
        cur = f.cfg["fans"].setdefault(fid, {})
        cur.update(name=str(v.get("name") or "").strip()[:40], managed=bool(v.get("managed")), min_pct=mn, base_pct=max(base, mn))
        f.forget(fid)
    if "enabled" in body:
        en = bool(body["enabled"])
        if en and not any(c["writable"] for c in f.channels):
            raise HTTPException(400, L("Die Lüfter sind nicht schreibbar – zuerst im Container-Template den Pfad „sys“ auf Read/Write stellen",
                                       "The fans are not writable – first set the path “sys” to Read/Write in the container template"))
        if en != f.cfg["enabled"]:
            ip = request.client.host if request.client else "?"
            if en:
                msg = L(f"Lüftersteuerung eingeschaltet (von {ip})", f"Fan control turned on (from {ip})")
            else:
                msg = L(f"Lüftersteuerung ausgeschaltet – Lüfter zurück ans BIOS (von {ip})", f"Fan control turned off – fans handed back to the BIOS (from {ip})")
            engine.store.add_event("info", "audit", msg)
        if not en:  # «aus» heisst: alle Lüfter ans BIOS, auch von Hand gestellte
            f.manual_stop()
        f.cfg["enabled"] = en
    f.save()
    await asyncio.to_thread(f.tick, rule_metrics(engine.snap), engine.rules.evaluate(rule_metrics(engine.snap)))
    return _fans_view()


@app.post("/api/fans/manual")
async def fans_manual(request: Request, body: dict = Body(...)):
    """Leistung von Hand: {"pct": 30–100, "minutes": null | 1–1440} oder {"off": true}."""
    require_setting(request)
    f = engine.fans
    if body.get("off"):
        await asyncio.to_thread(f.manual_stop)
    else:
        try:
            pct = float(body.get("pct"))
            minutes = int(body["minutes"]) if body.get("minutes") else None
        except (TypeError, ValueError):
            raise HTTPException(400, L("Leistung und Dauer müssen Zahlen sein", "Power and duration must be numbers")) from None
        if not 30 <= pct <= 100:
            raise HTTPException(400, L("Leistung: 30 bis 100 %", "Power: 30 to 100 %"))
        if minutes is not None and not 1 <= minutes <= 1440:
            raise HTTPException(400, L("Dauer: 1 Minute bis 24 Stunden", "Duration: 1 minute to 24 hours"))
        if not any(c["writable"] for c in f.channels):
            raise HTTPException(400, L("Die Lüfter sind nicht schreibbar", "The fans are not writable"))
        ip = request.client.host if request.client else "?"
        await asyncio.to_thread(f.manual_start, pct, minutes, L(f" (von {ip})", f" (from {ip})"))
    m = rule_metrics(engine.snap)
    await asyncio.to_thread(f.tick, m, engine.rules.evaluate(m))
    return _fans_view()


@app.post("/api/fans/rules")
async def fans_rules(request: Request, body: dict = Body(...)):
    require_setting(request)
    try:
        rules = validate_rules(body.get("rules"), {c["id"] for c in engine.fans.channels})
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    engine.fans.cfg["rules"] = rules
    engine.fans.save()
    engine.rules.reset()
    return _fans_view()


@app.post("/api/fans/calibrate")
async def fans_calibrate(request: Request, body: dict = Body(...)):
    require_setting(request)
    fid = str(body.get("id") or "")
    ch = engine.fans.ch(fid)
    if not ch or not ch["writable"]:
        raise HTTPException(400, L("Lüfter nicht steuerbar", "Fan cannot be controlled"))
    if engine.fans.calibrating:
        raise HTTPException(409, L("Es wird schon ein Lüfter gemessen", "A fan is already being measured"))

    async def run():
        try:
            await engine.fans.calibrate(fid, lambda: rule_metrics(engine.snap))
        except Exception as e:  # noqa: BLE001
            t = engine.fans.title(fid)
            engine.event("warn", "fans", L(f"Messen abgebrochen ({t}): {e}", f"Measurement aborted ({t}): {e}"))
    asyncio.get_running_loop().create_task(run())
    await asyncio.sleep(0.05)
    return {"ok": True, "seconds": 10 if S.demo else 50}


@app.post("/api/fans/bios")
async def fans_bios(request: Request, body: dict = Body(...)):
    require_setting(request)
    err = await asyncio.to_thread(engine.fans.to_bios, str(body.get("id") or ""))
    if err:
        raise HTTPException(400, err)
    return {"ok": True, "state": engine.fans.state}


@app.get("/api/unifi")
async def unifi_state(request: Request):
    require(request)
    return engine.unifi.state


@app.post("/api/settings/unifi-test")
async def settings_unifi_test(request: Request, body: dict = Body(default={})):
    """Verbindung prüfen, ohne zu speichern. Leerer oder unveränderter Schlüssel = der gespeicherte."""
    require_setting(request)
    if S.demo:
        from .demo import demo_unifi
        st = demo_unifi()
        return {"ok": True, "version": st["version"], "site": st["site"], "devices": len(st["devices"]), "clients": st["clients"]["total"], "classic": True}
    try:
        url = S.coerce("unifi_url", str(body.get("url") or S.unifi_url or "").strip())
        key = str(body.get("key") or "").strip()
        if not key or key == mask(S.unifi_key):
            key = S.unifi_key
        key = S.coerce("unifi_key", key)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not url or not key:
        raise HTTPException(400, L("Adresse und API-Key eintragen", "Enter the address and API key"))
    verify = body.get("verify")
    try:
        st = await UniFi().fetch(url, key, str(body.get("site") or S.unifi_site or ""), bool(S.unifi_tls_verify if verify is None else verify))
    except Exception as e:
        raise HTTPException(502, unifi_error(e))
    return {"ok": True, "version": st["version"], "site": st["site"], "devices": len(st["devices"]), "clients": st["clients"]["total"], "classic": st["classic"]}


@app.post("/api/settings/password")
async def settings_password(request: Request, body: dict = Body(...)):
    require_setting(request)
    if S.demo:
        raise HTTPException(400, L("Im Demo-Modus nicht möglich", "Not possible in demo mode"))
    cur, new = str(body.get("current", "")), str(body.get("new", ""))
    if not S.check_password(cur):
        await asyncio.sleep(1)
        raise HTTPException(400, L("Das aktuelle Passwort stimmt nicht", "The current password is wrong"))
    if len(new) < 8 or len(new) > 200:
        raise HTTPException(400, L("Das neue Passwort braucht mindestens 8 Zeichen", "The new password needs at least 8 characters"))
    S.set_password(new)
    engine.store.add_event("info", "audit", L("Passwort von NAS Pulse geändert, andere Anmeldungen abgemeldet",
                                              "NAS Pulse password changed, other sessions signed out"))
    resp = JSONResponse({"ok": True})  # neue Sitzung für dieses Gerät, alle anderen sind damit abgemeldet
    resp.set_cookie("np_session", make_token(), max_age=30 * 86400, httponly=True, samesite="strict",
                    secure=request.url.scheme == "https")
    return resp


@app.post("/api/settings/notify-test")
async def settings_notify_test(request: Request, body: dict = Body(default={})):
    require_setting(request)
    url = str(body.get("url") or S.notify_url or "").strip()
    try:
        url = S.coerce("notify_url", url)
    except ValueError as e:
        raise HTTPException(400, L(f"Adresse {e}", f"URL {e}"))
    err = await notify("NAS Pulse", L("Testnachricht – Benachrichtigungen funktionieren.", "Test message – notifications are working."), "info", url=url)
    if err:
        raise HTTPException(502, L(f"Nicht angekommen: {err}", f"Not delivered: {err}"))
    return {"ok": True}


@app.post("/api/logout")
async def logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie("np_session")
    return resp


@app.get("/api/snapshot")
async def snapshot(request: Request):
    require(request)
    return engine.snap


@app.get("/api/processes")
async def processes(request: Request):
    require(request)
    return sorted(engine.all_procs, key=lambda p: -p["cpu"])


@app.get("/api/history")
async def history(request: Request, keys: str = "cpu", range: int = 3600):
    require(request)
    return engine.store.history([k for k in keys.split(",") if k], max(60, min(range, S.history_days * 86400)))


@app.get("/api/history/keys")
async def history_keys(request: Request, prefix: str = "g_cpu:"):
    require(request)
    return engine.store.keys(prefix)


@app.get("/api/top")
async def top(request: Request, range: int = 86400):
    require(request)
    return {"items": engine.store.top(max(300, min(range, S.history_days * 86400))), "price_kwh": engine.tariff.price(), "currency": engine.tariff.currency}


def _stats(period: str, d: str | None) -> dict:
    if period not in PERIODS:
        raise HTTPException(400, L("Zeitraum: day, week, month oder year", "Period: day, week, month or year"))
    try:
        day = date.fromisoformat(d) if d else date.today()
    except ValueError:
        raise HTTPException(400, L("Datum im Format JJJJ-MM-TT", "Date in the format YYYY-MM-DD"))
    return compute_stats(engine.store, period, day, S.power_extra_w, engine.tariff.price())


@app.get("/api/stats")
async def stats(request: Request, period: str = "day", d: str | None = None):
    require(request)
    res = await asyncio.to_thread(_stats, period, d)
    res["currency"] = engine.tariff.currency
    res["extra_w"] = S.power_extra_w
    res["meter"] = "plug" if S.plug_url and not (engine.snap.get("power") or {}).get("ups") else "ups"
    return res


@app.get("/api/stats/summary")
async def stats_summary(request: Request):
    """Stromkosten heute / Woche / Monat / Jahr (für die Strom-Seite)."""
    require(request)
    out = {"currency": engine.tariff.currency, "extra_w": S.power_extra_w}
    for p in PERIODS:
        r = await asyncio.to_thread(compute_stats, engine.store, p, date.today(), S.power_extra_w, engine.tariff.price(), False)
        out[p] = {"label": r["label"], "kwh": r["total"]["kwh"], "cost": r["total"]["cost"], "cov": r["total"]["cov"],
                  "forecast": r.get("forecast"), "source": r["source"]}
    return out


@app.get("/api/stats.csv")
async def stats_csv(request: Request, period: str = "month", d: str | None = None):
    require(request)
    r = await asyncio.to_thread(_stats, period, d)
    cur = engine.tariff.currency
    if lang() == "en":
        head = ["Period", "Start", "CPU avg %", "CPU max %", "RAM avg %", "Temp avg °C", "Temp max °C", "Power avg W", "Energy kWh",
                f"Cost {cur}", "Received GB", "Sent GB", "Internet available %", "Latency avg ms", "Coverage %"]
    else:
        head = ["Zeitraum", "Start", "CPU Ø %", "CPU max %", "RAM Ø %", "Temp Ø °C", "Temp max °C", "Leistung Ø W", "Energie kWh",
                f"Kosten {cur}", "Empfangen GB", "Gesendet GB", "Internet verfügbar %", "Latenz Ø ms", "Messabdeckung %"]
    fmt = lambda v, k=1: "" if v is None else f"{v:.{k}f}"  # noqa: E731
    lines = [";".join(head)]
    for b in r["buckets"] + [{**r["total"], "label": L("Summe ", "Total ") + str(r["label"]), "start": r["start"]}]:
        lines.append(";".join([b["label"], time.strftime("%Y-%m-%d %H:%M", time.localtime(b["start"])), fmt(b["cpu"]), fmt(b["cpu_max"]),
                               fmt(b["mem"]), fmt(b["temp"]), fmt(b["temp_max"]), fmt(b["w_avg"]), fmt(b["kwh"], 3), fmt(b["cost"], 2),
                               fmt(b["rx"] / 1e9 if b["rx"] is not None else None, 2), fmt(b["tx"] / 1e9 if b["tx"] is not None else None, 2),
                               fmt(b["up"], 2), fmt(b["ms"]), fmt(b["cov"] * 100 if b["cov"] is not None else None, 0)]))
    name = f"nas-pulse-{period}-{r['date']}.csv"
    return Response("\ufeff" + "\r\n".join(lines) + "\r\n", media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/events")
async def events(request: Request, limit: int = 200, category: str | None = None):
    require(request)
    return engine.store.events(min(limit, 1000), category)


@app.get("/api/security")
async def get_security(request: Request):
    require(request)
    return engine.security


@app.post("/api/security/rescan")
async def rescan(request: Request):
    require(request)
    return await engine.run_security()


@app.get("/api/tariff")
async def tariff_state(request: Request):
    require(request)
    return engine.tariff.state()


@app.get("/api/tariff/search")
async def tariff_search(request: Request, q: str = ""):
    require(request)
    try:
        return await engine.tariff.search(q[:60])
    except RuntimeError as e:
        raise HTTPException(502, str(e))


@app.post("/api/tariff")
async def tariff_set(request: Request, body: dict = Body(...)):
    require_setting(request)
    try:
        mid = body.get("municipality_id")
        st = await engine.tariff.set(int(mid) if mid else None, str(body.get("category") or "H4"), body.get("operator") or None)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(502, str(e))
    if st["municipality"]:
        engine.store.add_event("info", "system", L(f"Strompreis: {st['municipality']['name']} ({st['category']})",
                                                   f"Electricity price: {st['municipality']['name']} ({st['category']})")
                               + (L(f", {st['rp_incl']:.2f} Rp./kWh inkl. MWST", f", {st['rp_incl']:.2f} Rp./kWh incl. VAT") if st["active"] else ""))
    else:
        engine.store.add_event("info", "system", L(f"Strompreis: fester Wert {S.price_kwh} pro kWh",
                                                   f"Electricity price: fixed value {S.price_kwh} per kWh"))
    return st


@app.post("/api/speedtest")
async def speedtest(request: Request):
    require(request)
    if S.demo:
        engine.inet.state["speedtest"] = {"ts": time.time(), "down_mbps": 912.4, "up_mbps": 48.7, "latency_ms": 11.2, "running": False}
        return engine.inet.state["speedtest"]
    res = await engine.inet.speedtest()
    if not res.get("error"):
        engine.store.add_event("info", "internet", f"Speedtest: ↓ {res['down_mbps']} Mbit/s, ↑ {res['up_mbps']} Mbit/s")
    return res


@app.get("/api/container/{cid}/logs")
async def container_logs(request: Request, cid: str, tail: int = 300):
    require(request)
    if S.demo:
        return {"logs": engine.demo.logs(cid)}
    return {"logs": await engine.docker.logs(cid, min(tail, 5000))}


@app.post("/api/container/{cid}/action")
async def container_action(request: Request, cid: str, body: dict = Body(...)):
    require(request, write=True)
    action, cpus, mem = body.get("action"), body.get("cpus"), body.get("mem")
    name = next((c["name"] for c in engine.containers if c["id"] == cid), cid[:12])
    ip = request.client.host if request.client else "?"
    try:
        if S.demo:
            msg = engine.demo.container_action(cid, action, cpus, mem)
        else:
            msg = await engine.docker.action(cid, action, cpus, mem)
    except Exception as e:
        engine.store.add_event("warn", "audit", L(f"Aktion '{action}' auf Container {name} fehlgeschlagen: {e}",
                                                  f"Action '{action}' on container {name} failed: {e}"))
        raise HTTPException(400, str(e))
    engine.store.add_event("info", "audit", L(f"Container {name} {msg} (von {ip})", f"Container {name} {msg} (from {ip})"))
    return {"ok": True, "message": f"{name} {msg}"}


@app.post("/api/process/{pid}/action")
async def process_action(request: Request, pid: int, body: dict = Body(...)):
    require(request, write=True)
    action = body.get("action")
    ip = request.client.host if request.client else "?"
    if S.demo:
        engine.store.add_event("info", "audit", L(f"[Demo] Prozess {pid}: {action}", f"[Demo] Process {pid}: {action}"))
        return {"ok": True, "message": L(f"[Demo] Aktion '{action}' ausgeführt", f"[Demo] Action '{action}' done")}
    try:
        p = psutil.Process(pid)
        name = p.name()
        if body.get("ctime") and abs(p.create_time() - float(body["ctime"])) > 1:
            raise HTTPException(409, L("Der Prozess existiert nicht mehr (PID wurde neu vergeben)", "The process no longer exists (PID was reassigned)"))
        kthread = p.ppid() == 2 or pid in (1, 2)
        if pid == os.getpid() or kthread:
            raise HTTPException(403, L("System-/Kernel-Prozess – geschützt", "System/kernel process – protected"))
        if action in ("term", "kill") and name in PROTECTED:
            raise HTTPException(403, L(f"{name} ist ein wichtiger Systemdienst und kann hier nicht beendet werden",
                                       f"{name} is an important system service and can't be ended here"))
        targets = [p] + (p.children(recursive=True) if action in ("throttle", "unthrottle") else [])
        if action == "term":
            p.terminate()
            msg = L("beendet (SIGTERM)", "ended (SIGTERM)")
        elif action == "kill":
            p.kill()
            msg = L("hart beendet (SIGKILL)", "killed (SIGKILL)")
        elif action == "throttle":
            for t in targets:
                with contextlib.suppress(Exception):
                    t.nice(19)
                with contextlib.suppress(Exception):
                    t.ionice(psutil.IOPRIO_CLASS_IDLE)
            msg = L(f"gedrosselt (niedrigste CPU-/IO-Priorität, {len(targets)} Prozesse)",
                    f"throttled (lowest CPU/IO priority, {len(targets)} processes)")
        elif action == "unthrottle":
            for t in targets:
                with contextlib.suppress(Exception):
                    t.nice(0)
                with contextlib.suppress(Exception):
                    t.ionice(psutil.IOPRIO_CLASS_BE, 4)
            msg = L("Priorität normalisiert", "priority back to normal")
        else:
            raise HTTPException(400, L("Unbekannte Aktion", "Unknown action"))
    except psutil.NoSuchProcess:
        raise HTTPException(404, L("Prozess existiert nicht mehr", "The process no longer exists"))
    except psutil.AccessDenied:
        raise HTTPException(403, L("Keine Berechtigung (Container braucht --pid=host und Root)", "Permission denied (the container needs --pid=host and root)"))
    engine.store.add_event("info", "audit", L(f"Prozess {name} (PID {pid}) {msg} (von {ip})", f"Process {name} (PID {pid}) {msg} (from {ip})"))
    return {"ok": True, "message": f"{name} {msg}"}


@app.websocket("/ws")
async def ws(websocket: WebSocket):
    if not _ws_authed(websocket):
        await websocket.close(code=4401)
        return
    await websocket.accept()
    engine.clients.add(websocket)
    try:
        if engine.snap:
            await websocket.send_json(engine.snap)
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        engine.clients.discard(websocket)


@app.websocket("/r/{rid}/ws")
async def ws_remote(websocket: WebSocket, rid: str):
    """Live-Daten eines anderen NAS Pulse durchreichen."""
    if not _ws_authed(websocket):
        await websocket.close(code=4401)
        return
    it = engine.remotes.get(rid)
    if not it:
        await websocket.close(code=4404)
        return
    await websocket.accept()
    from websockets.asyncio.client import connect as ws_connect
    uri = ("wss" if it["url"].startswith("https") else "ws") + ":" + it["url"].split(":", 1)[1] + "/ws"
    try:
        async with ws_connect(uri, additional_headers=engine.remotes.headers(it), max_size=2 ** 25, open_timeout=10,
                              ping_interval=20, ping_timeout=20) as up:
            async def down():
                async for msg in up:
                    await websocket.send_text(msg if isinstance(msg, str) else msg.decode())

            async def keep():
                while True:
                    await websocket.receive_text()

            tasks = [asyncio.create_task(down()), asyncio.create_task(keep())]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
    except WebSocketDisconnect:
        return
    except Exception as e:  # Server weg, Schlüssel falsch, Zeitüberschreitung
        log.info(L("Live-Verbindung zu %s: %s", "Live connection to %s: %s"), it["name"], e)
    with contextlib.suppress(Exception):
        await websocket.close(code=4502)


def run() -> None:
    import uvicorn
    uvicorn.run(app, host=os.environ.get("NP_BIND", "0.0.0.0"), port=S.port, log_level="warning", proxy_headers=False)


if __name__ == "__main__":
    run()
