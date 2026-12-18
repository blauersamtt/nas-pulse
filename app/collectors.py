# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 zerokool
"""Hardware-Sammler: CPU, RAM, Temperaturen, Lüfter, Strom (RAPL/USV/GPU), Netzwerk, Platten, Unraid, Internet."""
from __future__ import annotations

import asyncio
import glob
import logging
import os
import platform
import re
import shutil
import socket
import subprocess
import time

import httpx
import psutil

from .config import S
from .i18n import L
from .util import Rate, parse_ini, parse_ranges, read, read_int, to_float

log = logging.getLogger("naspulse")
IS_LINUX = platform.system() == "Linux"
SYS = S.sys


# --------------------------------------------------------------------------- CPU
class CpuCollector:
    def __init__(self) -> None:
        self.model = self._model()
        self.ncpu = psutil.cpu_count() or 1
        self.nphys = psutil.cpu_count(logical=False) or self.ncpu
        self.types = self._core_types()
        self.layout = self._layout()
        self._thr_prev: int | None = None
        self.throttle_total = 0
        self.last_throttle_ts = 0.0
        psutil.cpu_percent(percpu=True)
        psutil.cpu_times_percent()

    @staticmethod
    def _model() -> str:
        m = re.search(r"model name\s*:\s*(.+)", read("/proc/cpuinfo") or "")
        return m.group(1).strip() if m else (platform.processor() or "CPU")

    @staticmethod
    def _core_types() -> dict[int, str]:
        """Intel Hybrid (12th Gen+): P-Cores und E-Cores erkennen."""
        t: dict[int, str] = {}
        for kind, name in (("P", "cpu_core"), ("E", "cpu_atom")):
            for c in parse_ranges(read(f"{SYS}/devices/{name}/cpus")):
                t[c] = kind
        return t

    def _layout(self) -> list[dict]:
        cores: dict = {}
        ht = max(1, self.ncpu // max(1, self.nphys))
        for n in range(self.ncpu):
            base = f"{SYS}/devices/system/cpu/cpu{n}/topology"
            core_id = read_int(f"{base}/core_id")
            pkg = read_int(f"{base}/physical_package_id", 0) or 0
            if core_id is None:  # kein sysfs (Demo/Windows)
                core_id, pkg = (n // ht if ht > 1 else n), 0
            c = cores.setdefault((pkg, core_id), {"pkg": pkg, "core_id": core_id, "cpus": [], "type": self.types.get(n)})
            c["cpus"].append(n)
        out = sorted(cores.values(), key=lambda c: min(c["cpus"]))
        for i, c in enumerate(out):
            c["idx"] = i
        return out

    def _throttle_count(self) -> int | None:
        total, found = 0, False
        for n in range(self.ncpu):
            v = read_int(f"{SYS}/devices/system/cpu/cpu{n}/thermal_throttle/core_throttle_count")
            if v is not None:
                total += v
                found = True
        pk = read_int(f"{SYS}/devices/system/cpu/cpu0/thermal_throttle/package_throttle_count")
        if pk is not None:
            total += pk
            found = True
        return total if found else None

    def collect(self, core_temps: dict[int, float]) -> dict:
        per = psutil.cpu_percent(percpu=True)
        tp = psutil.cpu_times_percent()
        try:
            freqs = psutil.cpu_freq(percpu=True) or []
        except Exception:
            freqs = []
        cores = []
        for c in self.layout:
            cores.append({
                "id": c["idx"], "core_id": c["core_id"], "type": c["type"],
                "temp": core_temps.get(c["core_id"]),
                "cpus": [{"n": n, "pct": round(per[n], 1) if n < len(per) else 0.0,
                          "mhz": round(freqs[n].current) if n < len(freqs) and freqs[n].current else None}
                         for n in c["cpus"]],
            })
        thr = self._throttle_count()
        throttling = False
        delta = 0
        if thr is not None:
            if self._thr_prev is not None and thr > self._thr_prev:
                delta = thr - self._thr_prev
                self.throttle_total += delta
                self.last_throttle_ts = time.time()
                throttling = True
            self._thr_prev = thr
        mhz = [f.current for f in freqs if f and f.current]
        return {
            "total": round(sum(per) / len(per), 1) if per else 0.0,
            "user": round(getattr(tp, "user", 0) + getattr(tp, "nice", 0), 1),
            "system": round(getattr(tp, "system", 0) + getattr(tp, "irq", 0) + getattr(tp, "softirq", 0), 1),
            "iowait": round(getattr(tp, "iowait", 0), 1),
            "steal": round(getattr(tp, "steal", 0), 1),
            "load": [round(x, 2) for x in os.getloadavg()] if hasattr(os, "getloadavg") else None,
            "mhz_avg": round(sum(mhz) / len(mhz)) if mhz else None,
            "mhz_max": round(max(mhz)) if mhz else None,
            "threads": self.ncpu, "cores_phys": len(self.layout),
            "hybrid": bool(self.types),
            "cores": cores,
            "throttling": throttling, "throttle_delta": delta, "throttle_total": self.throttle_total,
            "last_throttle_ts": self.last_throttle_ts or None,
        }


# --------------------------------------------------------------------------- RAM
def collect_memory() -> dict:
    vm = psutil.virtual_memory()
    sw = psutil.swap_memory()
    shmem = getattr(vm, "shared", 0)
    arc = None
    arcstats = read("/proc/spl/kstat/zfs/arcstats")
    if arcstats:
        m = re.search(r"^size\s+\d+\s+(\d+)", arcstats, re.M)
        if m:
            arc = int(m.group(1))
    cached = getattr(vm, "cached", 0) + getattr(vm, "buffers", 0)
    return {
        "total": vm.total, "available": vm.available, "used": vm.total - vm.available,
        "percent": round(vm.percent, 1), "cached": cached, "shmem": shmem, "zfs_arc": arc,
        "swap_total": sw.total, "swap_used": sw.used, "swap_percent": round(sw.percent, 1),
    }


# --------------------------------------------------------------------------- Sensoren
_CHIP_KIND = [
    (re.compile(r"^(coretemp|k10temp|zenpower|cpu_thermal)"), "cpu"),
    (re.compile(r"^nvme"), "nvme"),
    (re.compile(r"^drivetemp"), "disk"),
    (re.compile(r"^(amdgpu|nouveau|radeon|i915|xe)"), "gpu"),
    (re.compile(r"^(nct|it8|w83|f71|asus|gigabyte|dell|thinkpad|acpitz)"), "board"),
    (re.compile(r"^pch"), "chipset"),
]


def _chip_kind(name: str) -> str:
    for rx, k in _CHIP_KIND:
        if rx.match(name):
            return k
    return "other"


def collect_sensors() -> dict:
    chips, fans, core_temps = [], [], {}
    cpu_temp, cpu_crit = None, None
    for hw in sorted(glob.glob(f"{SYS}/class/hwmon/hwmon*")):
        name = read(f"{hw}/name") or os.path.basename(hw)
        kind = _chip_kind(name)
        temps = []
        for inp in sorted(glob.glob(f"{hw}/temp*_input"), key=lambda p: int(re.search(r"temp(\d+)_", p).group(1))):
            base = inp[: -len("input")]
            v = read_int(inp)
            if v is None:
                continue
            t = v / 1000
            if t <= -40 or t >= 150:
                continue
            label = read(base + "label") or os.path.basename(base).rstrip("_")
            crit = read_int(base + "crit")
            mx = read_int(base + "max")
            temps.append({"label": label, "temp": round(t, 1),
                          "crit": crit / 1000 if crit else None, "max": mx / 1000 if mx else None})
            if name == "coretemp":
                m = re.match(r"Core (\d+)", label)
                if m:
                    core_temps[int(m.group(1))] = round(t, 1)
                if label.startswith("Package id"):
                    cpu_temp = max(cpu_temp or 0, t)
                    cpu_crit = crit / 1000 if crit else (mx / 1000 if mx else 100.0)
            elif name in ("k10temp", "zenpower") and label in ("Tctl", "Tdie"):
                if cpu_temp is None or label == "Tdie":
                    cpu_temp = t
                cpu_crit = cpu_crit or 95.0
        for inp in sorted(glob.glob(f"{hw}/fan*_input")):
            base = inp[: -len("input")]
            rpm = read_int(inp)
            if rpm is None:
                continue
            fans.append({"chip": name, "label": read(base + "label") or os.path.basename(base).rstrip("_"), "rpm": rpm})
        if temps:
            chips.append({"chip": name, "kind": kind, "temps": temps})
    if cpu_temp is None:  # Fallback: thermal_zone x86_pkg_temp
        for tz in glob.glob(f"{SYS}/class/thermal/thermal_zone*"):
            if read(f"{tz}/type") in ("x86_pkg_temp", "cpu-thermal"):
                v = read_int(f"{tz}/temp")
                if v:
                    cpu_temp = v / 1000
    return {"chips": chips, "fans": fans, "core_temps": core_temps,
            "cpu_temp": round(cpu_temp, 1) if cpu_temp is not None else None, "cpu_crit": cpu_crit}


# --------------------------------------------------------------------------- Strom
class PowerCollector:
    def __init__(self) -> None:
        self.zones = []
        for z in sorted(glob.glob(f"{SYS}/class/powercap/*-rapl:*")):
            name = read(f"{z}/name")
            if not name or not os.path.exists(f"{z}/energy_uj"):
                continue
            depth = os.path.basename(z).count(":")
            self.zones.append({"path": z, "name": name, "top": depth == 1,
                               "max": read_int(f"{z}/max_energy_range_uj", 0) or 0})
        self._prev: dict = {}
        self.readable = True

    def collect(self) -> dict:
        out, now = [], time.monotonic()
        for z in self.zones:
            e = read_int(f"{z['path']}/energy_uj")
            if e is None:
                self.readable = False
                continue
            prev = self._prev.get(z["path"])
            self._prev[z["path"]] = (e, now)
            if not prev:
                continue
            de = e - prev[0]
            if de < 0:
                de += z["max"]
            dt = now - prev[1]
            w = de / 1e6 / dt if dt > 0 and de >= 0 else -1
            if 0 <= w < 1500:  # Zähler-Reset (z. B. nach Standby) ergibt unsinnige Werte -> verwerfen
                out.append({"name": z["name"], "top": z["top"], "watts": round(w, 1)})
        pkg = sum(z["watts"] for z in out if z["top"] and z["name"].startswith("package")) or None
        return {"zones": out, "cpu_package": round(pkg, 1) if pkg else None,
                "rapl_available": bool(self.zones), "rapl_readable": self.readable}


def _recvn(s: socket.socket, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        chunk = s.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("closed")
        buf += chunk
    return buf


def apcupsd_status(hostport: str, timeout: float = 2.0) -> dict | None:
    host, port = hostport.rsplit(":", 1)
    with socket.create_connection((host, int(port)), timeout) as s:
        s.settimeout(timeout)
        s.sendall(b"\x00\x06status")
        kv = {}
        while True:
            n = int.from_bytes(_recvn(s, 2), "big")
            if n == 0:
                break
            line = _recvn(s, n).decode(errors="replace")
            if ":" in line:
                k, v = line.split(":", 1)
                kv[k.strip()] = v.strip()
    num = lambda k: to_float((kv.get(k) or "").split(" ")[0])  # noqa: E731
    load, nom = num("LOADPCT"), num("NOMPOWER")
    return {"source": "apcupsd", "model": kv.get("MODEL"), "status": kv.get("STATUS"),
            "load_pct": load, "watts": round(load / 100 * nom, 1) if load is not None and nom else None,
            "nominal_watts": nom, "battery_pct": num("BCHARGE"), "runtime_min": num("TIMELEFT"),
            "line_v": num("LINEV")}


def nut_status(hostport: str, timeout: float = 2.0) -> dict | None:
    host, port = hostport.rsplit(":", 1)
    with socket.create_connection((host, int(port)), timeout) as s:
        s.settimeout(timeout)
        f = s.makefile("rwb")

        def cmd(c: str, end: str) -> list[str]:
            f.write((c + "\n").encode())
            f.flush()
            lines = []
            while True:
                ln = f.readline().decode(errors="replace").strip()
                if not ln or ln.startswith("ERR") or ln.startswith(end):
                    return lines
                lines.append(ln)

        ups = [ln.split(" ")[1] for ln in cmd("LIST UPS", "END LIST UPS") if ln.startswith("UPS ")]
        if not ups:
            return None
        kv = {}
        for ln in cmd(f"LIST VAR {ups[0]}", "END LIST VAR"):
            m = re.match(r'VAR \S+ (\S+) "(.*)"', ln)
            if m:
                kv[m.group(1)] = m.group(2)
    load = to_float(kv.get("ups.load"))
    real = to_float(kv.get("ups.realpower"))
    nom = to_float(kv.get("ups.realpower.nominal"))
    watts = real if real is not None else (load / 100 * nom if load is not None and nom else None)
    return {"source": "nut", "model": kv.get("ups.model") or kv.get("device.model"), "status": kv.get("ups.status"),
            "load_pct": load, "watts": watts, "nominal_watts": nom, "battery_pct": to_float(kv.get("battery.charge")),
            "runtime_min": (to_float(kv.get("battery.runtime")) or 0) / 60 or None, "line_v": to_float(kv.get("input.voltage"))}


def collect_ups() -> dict | None:
    for fn, target in ((nut_status, S.nut), (apcupsd_status, S.apcupsd)):
        if not target:
            continue
        try:
            r = fn(target)
            if r:
                return r
        except Exception:
            continue
    return None


def collect_gpus() -> dict:
    """NVIDIA über nvidia-smi (falls per --runtime=nvidia verfügbar) + Intel/AMD iGPU-Takt."""
    gpus = []
    if shutil.which("nvidia-smi"):
        try:
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=index,name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,uuid",
                 "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5).stdout
            apps = subprocess.run(
                ["nvidia-smi", "--query-compute-apps=gpu_uuid,pid,process_name,used_memory", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=5).stdout
            procs: dict = {}
            for ln in apps.splitlines():
                p = [x.strip() for x in ln.split(",")]
                if len(p) >= 4:
                    procs.setdefault(p[0], []).append({"pid": int(p[1]), "name": os.path.basename(p[2]), "mem_mb": to_float(p[3])})
            for ln in out.splitlines():
                p = [x.strip() for x in ln.split(",")]
                if len(p) >= 8:
                    gpus.append({"vendor": "nvidia", "name": p[1], "util": to_float(p[2]), "mem_used_mb": to_float(p[3]),
                                 "mem_total_mb": to_float(p[4]), "temp": to_float(p[5]), "watts": to_float(p[6]),
                                 "procs": procs.get(p[7], [])})
        except Exception as e:  # pragma: no cover
            log.debug("nvidia-smi: %s", e)
    for card in sorted(glob.glob(f"{SYS}/class/drm/card[0-9]")):
        act = read_int(f"{card}/gt_act_freq_mhz") or read_int(f"{card}/gt/gt0/rps_act_freq_mhz")
        mx = read_int(f"{card}/gt_max_freq_mhz") or read_int(f"{card}/gt/gt0/rps_max_freq_mhz")
        busy = read_int(f"{card}/device/gpu_busy_percent")  # AMD
        if act is None and busy is None:
            continue
        vendor = {"0x8086": "intel", "0x1002": "amd"}.get(read(f"{card}/device/vendor") or "", "igpu")
        gpus.append({"vendor": vendor, "name": f"{vendor.upper()} GPU ({os.path.basename(card)})",
                     "util": busy if busy is not None else (round(act / mx * 100) if act is not None and mx else None),
                     "util_is_estimate": busy is None, "mhz": act, "max_mhz": mx, "procs": []})
    return {"gpus": gpus}


# --------------------------------------------------------------------------- Netzwerk
_VIRTUAL_IF = re.compile(r"^(lo|veth|docker\d|br-[0-9a-f]|virbr|vnet|tunl|ip6tnl|sit\d|gre|erspan|shim-|vhost|macvtap|dummy|bond_slave|tap)")


class NetCollector:
    def __init__(self) -> None:
        self.rate = Rate()

    def collect(self) -> list[dict]:
        now = time.monotonic()
        counters = psutil.net_io_counters(pernic=True)
        stats = psutil.net_if_stats()
        addrs = psutil.net_if_addrs()
        out = []
        for name, c in counters.items():
            rx = self.rate((name, "rx"), c.bytes_recv, now)
            tx = self.rate((name, "tx"), c.bytes_sent, now)
            st = stats.get(name)
            speed = st.speed if st and 0 < st.speed < 1_000_000 else 0
            ips = [a.address for a in addrs.get(name, []) if a.family == socket.AF_INET]
            out.append({
                "name": name, "up": bool(st and st.isup), "speed_mbps": speed, "mtu": st.mtu if st else None,
                "rx_bps": round(rx), "tx_bps": round(tx), "rx_total": c.bytes_recv, "tx_total": c.bytes_sent,
                "util_pct": round(max(rx, tx) * 8 / (speed * 1e6) * 100, 1) if speed else None,
                "errors": c.errin + c.errout, "drops": c.dropin + c.dropout, "ips": ips,
                "virtual": bool(_VIRTUAL_IF.match(name)),
            })
        out.sort(key=lambda i: (i["virtual"], -(i["rx_bps"] + i["tx_bps"])))
        return out


def collect_connections(pid_names: dict[int, str]) -> dict:
    try:
        conns = psutil.net_connections(kind="inet")
    except Exception as e:
        return {"error": str(e), "listen": [], "smb_clients": [], "ssh_sessions": [], "nfs_clients": [], "established": 0, "top_remote": []}
    listen, seen = [], set()
    smb: dict[str, int] = {}
    nfs: dict[str, int] = {}
    ssh: list[str] = []
    remote: dict[str, int] = {}
    est = 0
    for c in conns:
        is_udp = c.type == socket.SOCK_DGRAM
        if (c.status == psutil.CONN_LISTEN) or (is_udp and not c.raddr):
            ip, port = c.laddr.ip, c.laddr.port
            key = ("udp" if is_udp else "tcp", port, ip)
            if key in seen:
                continue
            seen.add(key)
            listen.append({"proto": key[0], "port": port, "ip": ip, "pid": c.pid, "proc": pid_names.get(c.pid or -1)})
        elif c.status == psutil.CONN_ESTABLISHED and c.raddr:
            est += 1
            r = c.raddr.ip.replace("::ffff:", "")
            remote[r] = remote.get(r, 0) + 1
            lp = c.laddr.port
            if lp in (445, 139):
                smb[r] = smb.get(r, 0) + 1
            elif lp == 2049:
                nfs[r] = nfs.get(r, 0) + 1
            elif lp == 22:
                ssh.append(r)
    listen.sort(key=lambda x: (x["proto"], x["port"]))
    return {
        "listen": listen, "established": est,
        "smb_clients": [{"ip": k, "conns": v} for k, v in sorted(smb.items())],
        "nfs_clients": [{"ip": k, "conns": v} for k, v in sorted(nfs.items())],
        "ssh_sessions": sorted(set(ssh)),
        "top_remote": [{"ip": k, "conns": v} for k, v in sorted(remote.items(), key=lambda x: -x[1])[:15]],
    }


# --------------------------------------------------------------------------- Platten-I/O
_DISK_RX = re.compile(r"^(sd[a-z]+|nvme\d+n\d+|md\d+(p\d+)?|hd[a-z]+|vd[a-z]+|xvd[a-z]+|PhysicalDrive\d+)$")


class DiskIoCollector:
    def __init__(self) -> None:
        self.rate = Rate()

    def collect(self) -> list[dict]:
        now = time.monotonic()
        try:
            io = psutil.disk_io_counters(perdisk=True) or {}
        except Exception:
            return []
        out = []
        for name, c in io.items():
            if not _DISK_RX.match(name):
                continue
            r = self.rate((name, "r"), c.read_bytes, now)
            w = self.rate((name, "w"), c.write_bytes, now)
            busy = getattr(c, "busy_time", None)
            util = self.rate((name, "b"), busy, now) / 10 if busy is not None else None  # ms/s -> %
            out.append({"name": name, "read_bps": round(r), "write_bps": round(w),
                        "util": round(min(util, 100), 1) if util is not None else None})
        return out


# --------------------------------------------------------------------------- Unraid
_CFG_CACHE: dict[str, tuple[float, dict]] = {}


def cfg_cached(path: str) -> dict:
    """INI-Datei lesen, aber nur neu parsen, wenn sie sich geändert hat (wird jede Sekunde gebraucht)."""
    try:
        mt = os.stat(path).st_mtime
    except OSError:
        return {}
    hit = _CFG_CACHE.get(path)
    if hit and hit[0] == mt:
        return hit[1]
    val = parse_ini(path)
    _CFG_CACHE[path] = (mt, val)
    return val


def unraid_disk_cfg() -> tuple[dict, dict, dict]:
    """(display, smart_all, smart_one) aus /boot/config – dieselben Quellen wie das Unraid-Dashboard:
    plugins/dynamix/dynamix.cfg [display] hot/max/hotssd/maxssd, smart-all.cfg (global) und smart-one.cfg (pro Platten-ID)."""
    base = S.boot_config
    dyn = cfg_cached(os.path.join(base, "plugins", "dynamix", "dynamix.cfg"))
    return (dyn.get("display") or {}), cfg_cached(os.path.join(base, "smart-all.cfg")), cfg_cached(os.path.join(base, "smart-one.cfg"))


def _lim(v) -> float | None:
    f = to_float(v)
    return f if f is not None and f >= 0 else None


def disk_temp_limits(d: dict, display: dict, one: dict) -> tuple[float, float]:
    """Warn- und Alarmgrenze einer Platte wie Unraid: eigener Wert der Platte, sonst global (HDD oder SSD).
    Unraids Standard: HDD 45/55 °C, SSD 60/70 °C."""
    own = one.get(d.get("id") or "")
    own = own if isinstance(own, dict) else {}
    ssd = d.get("rotational", "1") == "0"
    hot = _lim(own.get("hotTemp")) or _lim(d.get("hotTemp"))
    mx = _lim(own.get("maxTemp")) or _lim(d.get("maxTemp"))
    if hot is None:
        hot = (_lim(display.get("hotssd")) if ssd else None) or _lim(display.get("hot")) or (60.0 if ssd else 45.0)
    if mx is None:
        mx = (_lim(display.get("maxssd")) if ssd else None) or _lim(display.get("max")) or (70.0 if ssd else 55.0)
    return hot, mx


def temp_state(temp: float | None, hot: float | None, mx: float | None, top: float = 120) -> str | None:
    """Unraids exceed(): strikt grösser als die Grenze (45 °C ist noch ok, 46 °C nicht)."""
    if temp is None or hot is None:
        return None
    if mx and mx < temp <= top:
        return "crit"
    if hot and hot < temp <= top:
        return "warn"
    return "ok"


def collect_unraid() -> dict | None:
    var = parse_ini(f"{S.emhttp}/var.ini")
    if not var:
        return None
    disks = parse_ini(f"{S.emhttp}/disks.ini")
    i = lambda k, d=0: int(to_float(var.get(k), d) or d)  # noqa: E731
    total, pos, dt, db = i("mdResync"), i("mdResyncPos"), i("mdResyncDt"), i("mdResyncDb")
    action = var.get("mdResyncAction", "")
    parity = {
        "active": total > 0 and pos > 0,
        "paused": total > 0 and pos > 0 and dt == 0,
        "action": action,
        "label": (L("Paritätsprüfung", "Parity check") if action.startswith("check") else
                  L("Rebuild / Parität wird aufgebaut", "Rebuild / building parity") if action.startswith("recon") else
                  L("Platte wird genullt (Clear)", "Clearing disk (zeroing)") if action.startswith("clear") else action or None),
        "pct": round(pos / total * 100, 2) if total else None,
        "speed_bps": round(db / dt * 1024) if dt and db else None,
        "eta_s": round(dt * (total - pos) / db) if db and total else None,
        "errors": i("sbSyncErrs") if total else None,
        "last_check_ts": i("sbSynced") or None,
        "last_errors": i("sbSyncErrs"),
        "last_exit": var.get("sbSyncExit"),
    }
    devices = []
    display, _, one = unraid_disk_cfg()
    for sec, d in disks.items():
        if not isinstance(d, dict):
            continue
        status = d.get("status", "")
        if status.startswith("DISK_NP") and not d.get("id"):
            continue
        t = d.get("temp", "")
        temp = to_float(t)
        hot, mx = disk_temp_limits(d, display, one)
        devices.append({
            "temp_hot": hot, "temp_max": mx, "temp_state": temp_state(temp, hot, mx),
            "name": d.get("name", sec), "device": d.get("device"), "id": d.get("id"),
            "type": d.get("type"), "status": status, "color": d.get("color"),
            "temp": temp, "spun_down": d.get("spundown") == "1" or t == "*",
            "errors": int(to_float(d.get("numErrors"), 0) or 0),
            "size": int(to_float(d.get("fsSize"), 0) or 0) * 1024,
            "free": int(to_float(d.get("fsFree"), 0) or 0) * 1024,
            "rotational": d.get("rotational", "1") == "1", "fs": d.get("fsType"),
        })
    return {
        "name": var.get("NAME"), "version": var.get("version"),
        "array_state": var.get("mdState"), "fs_state": var.get("fsState"),
        "num_disabled": i("mdNumDisabled"), "num_invalid": i("mdNumInvalid"), "num_missing": i("mdNumMissing"),
        "parity": parity, "devices": devices,
    }


# --------------------------------------------------------------------------- Internet
def default_gateway() -> str | None:
    txt = read("/proc/net/route")
    if not txt:
        return None
    for ln in txt.splitlines()[1:]:
        p = ln.split()
        if len(p) > 2 and p[1] == "00000000":
            g = int(p[2], 16)
            return socket.inet_ntoa(g.to_bytes(4, "little"))
    return None


async def probe(host: str, timeout: float = 2.0) -> float | None:
    """ICMP-Ping (falls verfügbar), sonst TCP-Verbindungszeit."""
    if IS_LINUX and shutil.which("ping"):
        try:
            p = await asyncio.create_subprocess_exec("ping", "-n", "-c", "1", "-W", str(int(timeout)), host,
                                                     stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            out, _ = await asyncio.wait_for(p.communicate(), timeout + 1)
            m = re.search(rb"time[=<]([\d.]+)", out)
            if m:
                return float(m.group(1))
        except Exception:
            pass
    return await asyncio.to_thread(_tcp_probe, host, timeout)


def _tcp_probe(host: str, timeout: float) -> float | None:
    """TCP-Verbindungszeit – in eigenem Thread gemessen, damit eine volle Event-Loop das Ergebnis nicht verfälscht."""
    for port in (443, 53, 80):
        t0 = time.perf_counter()
        try:
            socket.create_connection((host, port), timeout).close()
            return round((time.perf_counter() - t0) * 1000, 1)
        except ConnectionRefusedError:
            return round((time.perf_counter() - t0) * 1000, 1)  # Host antwortet -> erreichbar
        except OSError:
            continue
    return None


class InternetMonitor:
    def __init__(self) -> None:
        self.state: dict = {"online": None, "latency_ms": None, "loss_pct": None, "targets": [], "gateway": None,
                            "dns_ms": None, "public_ip": None, "outages": [], "speedtest": None, "checked_ts": None}
        self._hist: dict[str, list[bool]] = {}
        self._outage_start: float | None = None
        self._pubip_ts = 0.0
        self.speedtest_running = False
        self.on_event = None  # Callback(level, category, msg)

    async def check(self) -> dict:
        targets = S.ping_targets
        res = await asyncio.gather(*(probe(t) for t in targets)) if targets else []
        tlist = []
        for t, ms in zip(targets, res):
            h = self._hist.setdefault(t, [])
            h.append(ms is not None)
            del h[:-30]
            tlist.append({"host": t, "ms": ms, "ok": ms is not None, "loss_pct": round(100 - sum(h) / len(h) * 100)})
        oks = [x["ms"] for x in tlist if x["ok"]]
        online = bool(oks) if targets else None
        gw_ip = default_gateway()
        gw_ms = await probe(gw_ip, 1.5) if gw_ip else None
        dns_ms = None
        try:
            t0 = time.perf_counter()
            await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(S.dns_test, 443), 3)
            dns_ms = round((time.perf_counter() - t0) * 1000, 1)
        except Exception:
            pass
        now = time.time()
        if online is False and self._outage_start is None:
            self._outage_start = now
            if self.on_event:
                self.on_event("crit", "internet", L("Internetverbindung unterbrochen", "Internet down")
                              + ("" if gw_ms else L(" (auch Router nicht erreichbar)", " (router not reachable either)")))
        elif online and self._outage_start is not None:
            dur = now - self._outage_start
            self.state["outages"].insert(0, {"start": self._outage_start, "end": now, "dur_s": round(dur)})
            del self.state["outages"][20:]
            if self.on_event:
                self.on_event("info", "internet", L(f"Internet wieder da nach {round(dur)} s", f"Internet back after {round(dur)} s"))
            self._outage_start = None
        if online and S.public_ip_url and now - self._pubip_ts > 1800:
            self._pubip_ts = now
            try:
                async with httpx.AsyncClient(timeout=5) as c:
                    r = await c.get(S.public_ip_url)
                    if r.status_code == 200 and len(r.text) < 64:
                        self.state["public_ip"] = r.text.strip()
            except Exception:
                pass
        all_h = [v for h in self._hist.values() for v in h]
        self.state.update({
            "online": online, "latency_ms": round(sum(oks) / len(oks), 1) if oks else None,
            "loss_pct": round(100 - sum(all_h) / len(all_h) * 100, 1) if all_h else None,
            "targets": tlist, "gateway": {"ip": gw_ip, "ms": gw_ms} if gw_ip else None,
            "dns_ms": dns_ms, "checked_ts": now, "outage_since": self._outage_start,
        })
        return self.state

    async def speedtest(self) -> dict:
        if self.speedtest_running:
            return {"error": L("läuft bereits", "already running")}
        self.speedtest_running = True
        self.state["speedtest"] = {**(self.state.get("speedtest") or {}), "running": True}
        base = S.speedtest_url.rstrip("/")
        result: dict = {"ts": time.time(), "running": False}
        try:
            async with httpx.AsyncClient(timeout=60) as c:
                t0 = time.perf_counter()
                await c.get(f"{base}/__down?bytes=0")
                result["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
                size, got = 50_000_000, 0
                t0 = time.perf_counter()
                async with c.stream("GET", f"{base}/__down?bytes={size}") as r:
                    async for chunk in r.aiter_bytes():
                        got += len(chunk)
                result["down_mbps"] = round(got * 8 / (time.perf_counter() - t0) / 1e6, 1)
                up = os.urandom(15_000_000)
                t0 = time.perf_counter()
                await c.post(f"{base}/__up", content=up)
                result["up_mbps"] = round(len(up) * 8 / (time.perf_counter() - t0) / 1e6, 1)
        except Exception as e:
            result["error"] = str(e) or e.__class__.__name__
        finally:
            self.speedtest_running = False
        self.state["speedtest"] = result
        return result
