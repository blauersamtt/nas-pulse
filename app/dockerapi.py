# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 zerokool
"""Docker-Engine über den Unix-Socket: Container-Liste, Live-Statistiken, Inspect-Daten, Aktionen, Logs."""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from datetime import datetime

import httpx

from .i18n import L
from .util import Rate, read

log = logging.getLogger("naspulse")


def _parse_ts(s: str | None) -> float | None:
    if not s or s.startswith("0001"):
        return None
    try:
        s = re.sub(r"(\.\d{6})\d*", r"\1", s).replace("Z", "+00:00")
        return datetime.fromisoformat(s).timestamp()
    except ValueError:
        return None


def _own_container_id() -> str | None:
    m = re.search(r"containers/([0-9a-f]{64})", read("/proc/self/mountinfo") or "")
    return m.group(1) if m else None



def fmt_bytes(b: int) -> str:
    gb = b / 1024 ** 3
    return f"{gb:.1f} GB".replace(".0 GB", " GB") if gb >= 1 else f"{b / 1024 ** 2:.0f} MB"


# Rückmeldungen nach Container-Aktionen (werden als „<Name> <Text>“ angezeigt; auch vom Demo-Modus genutzt)
def action_done(action: str) -> str:
    return {"start": L("gestartet", "started"), "stop": L("gestoppt", "stopped"), "restart": L("neu gestartet", "restarted"),
            "pause": L("pausiert", "paused"), "unpause": L("fortgesetzt", "resumed")}[action]


def cpu_limited(cpus) -> str:
    return L(f"auf {cpus} CPU-Kerne begrenzt", f"limited to {cpus} CPU cores")


def mem_limited(size: str) -> str:
    return L(f"auf {size} RAM begrenzt", f"limited to {size} RAM")


class DockerMonitor:
    def __init__(self, sock: str) -> None:
        self.sock = sock
        self.available = os.path.exists(sock)
        self.client = httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=sock), base_url="http://docker",
                                        timeout=15) if self.available else None
        self.containers: list[dict] = []
        self.error: str | None = None if self.available else L("Docker-Socket nicht gemountet", "Docker socket not mounted")
        self._inspect: dict = {}
        self._prev_cpu: dict = {}
        self._prev_state: dict = {}
        self.rate = Rate()
        self.images: dict[str, float] = {}
        self._images_ts = 0.0
        self.self_id = _own_container_id()
        self.on_event = None

    async def _get(self, path: str, **params):
        r = await self.client.get(path, params=params)
        r.raise_for_status()
        return r.json()

    async def refresh(self) -> list[dict]:
        if not self.client:
            return []
        try:
            lst = await self._get("/containers/json", all="true")
        except Exception as e:
            self.error = L(f"Docker nicht erreichbar: {e}", f"Docker unreachable: {e}")
            return self.containers
        self.error = None
        now = time.time()
        if now - self._images_ts > 600:
            self._images_ts = now
            try:
                for im in await self._get("/images/json"):
                    self.images[im["Id"]] = im.get("Created", 0)
            except Exception:
                pass

        sem = asyncio.Semaphore(8)

        async def stats(c):
            async with sem:
                try:
                    return c["Id"], await self._get(f"/containers/{c['Id']}/stats", stream="false", **{"one-shot": "true"})
                except Exception:
                    return c["Id"], None

        async def inspect(c):
            cached = self._inspect.get(c["Id"])
            sk = (c["State"], c.get("Status", "").split(" ")[0])
            if cached and cached[0] == sk and now - cached[1] < 60:
                return
            async with sem:
                try:
                    self._inspect[c["Id"]] = (sk, now, await self._get(f"/containers/{c['Id']}/json"))
                except Exception:
                    pass

        running = [c for c in lst if c["State"] == "running"]
        results = await asyncio.gather(*(stats(c) for c in running), *(inspect(c) for c in lst))
        st_map = dict(r for r in results[: len(running)] if r)

        out = []
        mono = time.monotonic()
        for c in lst:
            cid = c["Id"]
            name = (c.get("Names") or ["/" + cid[:12]])[0].lstrip("/")
            ins = (self._inspect.get(cid) or (None, None, {}))[2]
            hc, cfg, state = ins.get("HostConfig", {}) or {}, ins.get("Config", {}) or {}, ins.get("State", {}) or {}
            labels = c.get("Labels") or {}
            item = {
                "id": cid, "short": cid[:12], "name": name, "image": c.get("Image"), "state": c["State"],
                "status": c.get("Status"), "health": (state.get("Health") or {}).get("Status"),
                "icon": labels.get("net.unraid.docker.icon"), "webui": labels.get("net.unraid.docker.webui"),
                "created": c.get("Created"), "started_at": _parse_ts(state.get("StartedAt")),
                "finished_at": _parse_ts(state.get("FinishedAt")), "exit_code": state.get("ExitCode"),
                "restart_count": ins.get("RestartCount", 0), "oom_killed": state.get("OOMKilled", False),
                "privileged": hc.get("Privileged", False), "network_mode": hc.get("NetworkMode"),
                "nano_cpus": hc.get("NanoCpus") or 0, "cpuset": hc.get("CpusetCpus") or "",
                "mem_limit_cfg": hc.get("Memory") or 0, "cap_add": hc.get("CapAdd") or [],
                "devices": [d.get("PathOnHost") for d in (hc.get("Devices") or [])],
                "user": cfg.get("User") or "root",
                "docker_sock": any("docker.sock" in (m.get("Source") or "") for m in ins.get("Mounts", [])),
                "ports": [{"ip": p.get("IP"), "public": p.get("PublicPort"), "private": p.get("PrivatePort"), "proto": p.get("Type")}
                          for p in c.get("Ports", []) if p.get("PublicPort")],
                "image_created": self.images.get(c.get("ImageID", "")),
                "self": cid == self.self_id,
                "cpu": 0.0, "mem": 0, "mem_limit": 0, "net_rx_bps": 0, "net_tx_bps": 0, "blk_r_bps": 0, "blk_w_bps": 0, "pids": 0,
            }
            s = st_map.get(cid)
            if s:
                cpu_total = ((s.get("cpu_stats") or {}).get("cpu_usage") or {}).get("total_usage")
                sys_total = (s.get("cpu_stats") or {}).get("system_cpu_usage")
                prev = self._prev_cpu.get(cid)
                if cpu_total is not None and sys_total:
                    if prev and sys_total > prev[1] and cpu_total >= prev[0]:
                        item["cpu"] = round((cpu_total - prev[0]) / (sys_total - prev[1]) * 100, 2)
                    self._prev_cpu[cid] = (cpu_total, sys_total)
                ms = s.get("memory_stats") or {}
                mst = ms.get("stats") or {}
                inactive = mst.get("inactive_file", mst.get("total_inactive_file", mst.get("cache", 0))) or 0
                item["mem"] = max(0, (ms.get("usage") or 0) - inactive)
                item["mem_limit"] = ms.get("limit") or 0
                rx = sum(n.get("rx_bytes", 0) for n in (s.get("networks") or {}).values())
                tx = sum(n.get("tx_bytes", 0) for n in (s.get("networks") or {}).values())
                item["net_rx_bps"] = round(self.rate((cid, "rx"), rx, mono))
                item["net_tx_bps"] = round(self.rate((cid, "tx"), tx, mono))
                br = bw = 0
                for e in ((s.get("blkio_stats") or {}).get("io_service_bytes_recursive") or []):
                    op = (e.get("op") or "").lower()
                    if op == "read":
                        br += e.get("value", 0)
                    elif op == "write":
                        bw += e.get("value", 0)
                item["blk_r_bps"] = round(self.rate((cid, "br"), br, mono))
                item["blk_w_bps"] = round(self.rate((cid, "bw"), bw, mono))
                item["pids"] = (s.get("pids_stats") or {}).get("current", 0)
            self._detect_changes(item)
            out.append(item)
        ids = {c["id"] for c in out}
        for k in list(self._inspect):
            if k not in ids:
                del self._inspect[k]
        out.sort(key=lambda c: (c["state"] != "running", -c["cpu"], c["name"].lower()))
        self.containers = out
        return out

    def _detect_changes(self, c: dict) -> None:
        prev = self._prev_state.get(c["id"])
        self._prev_state[c["id"]] = (c["state"], c["health"], c["restart_count"])
        if not prev or not self.on_event:
            return
        if prev[0] == "running" and c["state"] == "exited":
            if c["oom_killed"]:
                self.on_event("crit", "container", L(f"Container {c['name']} wurde wegen Speichermangel beendet (OOM)",
                                                     f"Container {c['name']} was killed due to out of memory (OOM)"))
            elif c["exit_code"] not in (0, None, 143, 137):
                self.on_event("warn", "container", L(f"Container {c['name']} unerwartet beendet (Exit-Code {c['exit_code']})",
                                                     f"Container {c['name']} exited unexpectedly (exit code {c['exit_code']})"))
            else:
                self.on_event("info", "container", L(f"Container {c['name']} gestoppt", f"Container {c['name']} stopped"))
        elif prev[0] != "running" and c["state"] == "running":
            self.on_event("info", "container", L(f"Container {c['name']} gestartet", f"Container {c['name']} started"))
        if c["health"] == "unhealthy" and prev[1] != "unhealthy":
            self.on_event("warn", "container", L(f"Container {c['name']} ist 'unhealthy' (Healthcheck schlägt fehl)",
                                                 f"Container {c['name']} is 'unhealthy' (health check failing)"))
        if c["restart_count"] and prev[2] is not None and c["restart_count"] > prev[2]:
            self.on_event("warn", "container", L(f"Container {c['name']} wurde neu gestartet (Neustarts: {c['restart_count']})",
                                                 f"Container {c['name']} was restarted (restarts: {c['restart_count']})"))

    async def top_map(self) -> dict[int, str]:
        """Fallback-Zuordnung PID -> Container über 'docker top'."""
        out: dict[int, str] = {}
        for c in self.containers:
            if c["state"] != "running":
                continue
            try:
                t = await self._get(f"/containers/{c['id']}/top")
                idx = t["Titles"].index("PID")
                for row in t["Processes"]:
                    out[int(row[idx])] = c["id"]
            except Exception:
                continue
        return out

    async def _update(self, cid: str, body: dict) -> None:
        r = await self.client.post(f"/containers/{cid}/update", json=body)
        if r.status_code != 200:
            raise RuntimeError(r.json().get("message", r.text) if r.content else str(r.status_code))

    async def action(self, cid: str, action: str, cpus: float | None = None, mem: int | None = None) -> str:
        if not self.client:
            raise RuntimeError(L("Docker nicht verfügbar", "Docker not available"))
        if cid == self.self_id and action in ("stop", "pause", "limit", "memlimit"):
            raise RuntimeError(L("NAS Pulse kann sich nicht selbst stoppen, pausieren oder begrenzen",
                                 "NAS Pulse cannot stop, pause or limit itself"))
        if action in ("start", "stop", "restart", "pause", "unpause"):
            params = {"t": "20"} if action in ("stop", "restart") else {}
            r = await self.client.post(f"/containers/{cid}/{action}", params=params, timeout=90)
            if r.status_code not in (204, 304):
                raise RuntimeError(r.json().get("message", r.text) if r.content else str(r.status_code))
            return action_done(action)
        if action in ("limit", "unlimit"):
            nano = int(float(cpus or 0) * 1e9) if action == "limit" else 0
            if action == "limit" and nano < 1e8:
                raise RuntimeError(L("Mindestens 0.1 CPU-Kerne", "At least 0.1 CPU cores"))
            r = await self.client.post(f"/containers/{cid}/update", json={"NanoCpus": nano})
            if r.status_code != 200:
                raise RuntimeError(r.json().get("message", r.text))
            self._inspect.pop(cid, None)
            return cpu_limited(cpus) if action == "limit" else L("CPU-Begrenzung aufgehoben", "CPU limit removed")
        if action == "memlimit":
            b = int(mem or 0)
            if b < 64 * 1024 * 1024:
                raise RuntimeError(L("Mindestens 64 MB", "At least 64 MB"))
            # Swap-Grenze immer mitsetzen (wie „docker update -m“: 2× RAM), sonst lehnt Docker je nach
            # bisherigem Wert ab („Memory limit should be smaller than already set memoryswap limit“)
            await self._update(cid, {"Memory": b, "MemorySwap": 2 * b})
            self._inspect.pop(cid, None)
            return mem_limited(fmt_bytes(b))
        if action == "memunlimit":
            try:
                await self._update(cid, {"Memory": -1, "MemorySwap": -1})
            except RuntimeError:
                # ältere runc: erst Swap-, dann RAM-Grenze lösen
                await self._update(cid, {"MemorySwap": -1})
                await self._update(cid, {"Memory": -1})
            self._inspect.pop(cid, None)
            return L("RAM-Begrenzung aufgehoben", "RAM limit removed")
        raise RuntimeError(L("Unbekannte Aktion", "Unknown action"))

    async def logs(self, cid: str, tail: int = 300) -> str:
        if not self.client:
            return ""
        r = await self.client.get(f"/containers/{cid}/logs",
                                  params={"stdout": "1", "stderr": "1", "tail": str(tail), "timestamps": "1"})
        data = r.content
        if data[:1] in (b"\x00", b"\x01", b"\x02") and data[1:4] == b"\x00\x00\x00":
            out, i = [], 0
            while i + 8 <= len(data):
                size = int.from_bytes(data[i + 4:i + 8], "big")
                out.append(data[i + 8:i + 8 + size])
                i += 8 + size
            data = b"".join(out)
        return data.decode("utf-8", "replace")
