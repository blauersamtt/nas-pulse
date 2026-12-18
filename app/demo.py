# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 zerokool
"""Demo-Modus (NP_DEMO=1): realistische Fantasiedaten eines Unraid-Servers mit i9-12900K.
Zum Ausprobieren der Oberfläche ohne Unraid – gleiche Datenstruktur wie die echten Sammler."""
from __future__ import annotations

import math
import os
import random
import time

from .dockerapi import action_done, cpu_limited, mem_limited
from .i18n import L, Txt
from .procs import match_rules

GB = 2**30
T0 = time.time()


def _w(base: float, amp: float, period: float = 60, noise: float = 0.0) -> float:
    t = time.time() - T0
    return max(0.0, base + amp * math.sin(t / period * 2 * math.pi) + random.uniform(-noise, noise))


CONTAINERS = [
    ("plex", "plexinc/pms-docker", "https://raw.githubusercontent.com/linuxserver/docker-templates/master/linuxserver.io/img/plex-logo.png"),
    ("tdarr", "ghcr.io/haveagitgat/tdarr", None),
    ("immich", "ghcr.io/immich-app/immich-server", None),
    ("nextcloud", "lscr.io/linuxserver/nextcloud", None),
    ("sabnzbd", "lscr.io/linuxserver/sabnzbd", None),
    ("homeassistant", "ghcr.io/home-assistant/home-assistant", None),
    ("mariadb", "lscr.io/linuxserver/mariadb", None),
    ("radarr", "lscr.io/linuxserver/radarr", None),
    ("nas-pulse", "nas-pulse", None),
    ("vaultwarden", "vaultwarden/server", None),
    ("old-minecraft", "itzg/minecraft-server", None),
]


class Demo:
    def backfill(self, store) -> None:
        """7 Tage Beispiel-Verlauf anlegen (nur wenn noch keiner da ist), damit Verlauf und Heatmap etwas zeigen."""
        now = int(time.time())
        with store.lock:
            if store.db.execute("SELECT 1 FROM metrics WHERE ts < ? LIMIT 1", (now - 86400,)).fetchone():
                return
            rows, rnd = [], random.Random(7)
            for ts in range(now - 7 * 86400, now - 600, 600):
                lt = time.localtime(ts)
                h, wd = lt.tm_hour + lt.tm_min / 60, lt.tm_wday
                evening = math.exp(-((h - 21) ** 2) / 6) * (1.35 if wd >= 4 else 1.0)  # Plex & Co. abends, am Wochenende mehr
                night = math.exp(-((h - 3.5) ** 2) / 1.5) * (1.0 if wd == 0 else 0.45)  # Mover/Backup nachts, montags Parität
                cpu = 6 + 34 * evening + 28 * night + rnd.uniform(-3, 3)
                pkg = 22 + cpu * 1.55 + rnd.uniform(-2, 2)
                vals = {"cpu": cpu, "mem": 61 + 8 * evening + rnd.uniform(-1, 1), "iowait": 2 + 14 * night + rnd.uniform(0, 2),
                        "cpu_temp": 38 + cpu * 0.55 + rnd.uniform(-1, 1), "pkg_w": pkg, "ups_w": pkg + 72 + 6 * night,
                        "net_rx": (0.4 + 6 * evening) * 1e6 * rnd.uniform(0.8, 1.2), "net_tx": (0.1 + 2.2 * evening) * 1e6 * rnd.uniform(0.8, 1.2),
                        "inet_ms": 11 + rnd.uniform(-1.5, 3), "inet_up": 1,
                        "g_cpu:plex": 2 + 22 * evening, "g_cpu:tdarr": 1 + 9 * night + 6 * evening, "g_cpu:immich": 1.5 + 3 * night,
                        "g_cpu:shfs": 0.5 + 4 * night, "g_w:plex": 1 + 24 * evening, "g_w:tdarr": 0.5 + 12 * night,
                        "g_mem:immich": (3.4 + 1.2 * night) * GB, "g_mem:plex": (1.6 + 2.2 * evening) * GB,
                        "g_mem:tdarr": (0.9 + 1.8 * night) * GB, "g_mem:Home Assistant": 1.1 * GB + rnd.uniform(-5e7, 5e7)}
                rows += [(ts, k, round(max(0.0, v), 2)) for k, v in vals.items()]
                age_d = (now - ts) / 86400
                rows += [(ts, "cap_used:array", 33.9e12 - age_d * 41e9 + rnd.uniform(-2e9, 2e9)), (ts, "cap_size:array", 42e12),
                         (ts, "cap_used:cache", 1.1e12 + 0.25e12 * math.sin(ts / 86400 * 2 * math.pi) + rnd.uniform(-5e9, 5e9)), (ts, "cap_size:cache", 2e12),
                         (ts, "disk_sleep:disk2", 1 if lt.tm_hour < 7 or 9 <= lt.tm_hour < 17 else 0),
                         (ts, "disk_sleep:disk3", 0 if 18 <= lt.tm_hour < 23 else 1), (ts, "disk_sleep:disk1", 0), (ts, "disk_sleep:parity", 0)]
                rows += [(ts, "m_rx", round(-15.6 + 0.15 * math.sin(ts / 13750) + rnd.uniform(-0.08, 0.08), 2)),
                         (ts, "m_temp", round(51 + 2.5 * math.sin((h - 9) / 24 * 2 * math.pi), 2))]
                busy = 1 if 18 <= lt.tm_hour < 23 else 0  # abends drehen die Platten-Lüfter hoch
                rows += [(ts, "fan:CPU_FAN", round(1650 + 400 * evening + rnd.uniform(-40, 40))),
                         (ts, "fan:SYS_FAN1", round(760 + 380 * busy + rnd.uniform(-20, 20))),
                         (ts, "fan:SYS_FAN2", round(780 + 370 * busy + rnd.uniform(-20, 20))), (ts, "fan:SYS_FAN3", 0)]
            store.db.executemany("INSERT INTO metrics VALUES (?,?,?)", rows)
            # Stundenwerte für das Jahr davor (Auswertung Monat/Jahr), im Winter etwas mehr Last
            hrows = []
            for ts in range((now - 365 * 86400) // 3600 * 3600, now - 7 * 86400, 3600):
                lt = time.localtime(ts)
                h, wd = lt.tm_hour + 0.5, lt.tm_wday
                season = 1 + 0.25 * math.cos((lt.tm_yday - 15) / 365 * 2 * math.pi)
                evening = math.exp(-((h - 21) ** 2) / 6) * (1.35 if wd >= 4 else 1.0) * season
                night = math.exp(-((h - 3.5) ** 2) / 1.5) * (1.0 if wd == 0 else 0.45)
                cpu = max(1.0, 6 + 34 * evening + 28 * night + rnd.uniform(-3, 3))
                pkg = 22 + cpu * 1.55
                vals = {"cpu": (cpu, min(100.0, cpu * 1.6)), "mem": (61 + 8 * evening, 70 + 8 * evening), "iowait": (2 + 14 * night, 5 + 20 * night),
                        "cpu_temp": (38 + cpu * 0.55, 45 + cpu * 0.8), "pkg_w": (pkg, pkg * 1.5), "ups_w": (pkg + 72 + 6 * night, pkg * 1.5 + 80),
                        "net_rx": ((0.4 + 6 * evening) * 1e6, (0.8 + 9 * evening) * 1e6), "net_tx": ((0.1 + 2.2 * evening) * 1e6, (0.2 + 4 * evening) * 1e6),
                        "inet_ms": (11 + rnd.uniform(-1, 3), 25.0), "inet_up": (1.0 if rnd.random() > 0.003 else 0.4, 1.0),
                        "price": (0.2734 if lt.tm_year < 2026 else 0.2861, 0.2861),
                        "g_cpu:plex": (2 + 22 * evening, 4 + 40 * evening), "g_cpu:tdarr": (1 + 9 * night + 6 * evening, 30.0),
                        "g_cpu:immich": (1.5 + 3 * night, 12.0), "g_cpu:shfs": (0.5 + 4 * night, 9.0),
                        "g_w:plex": (1 + 24 * evening, 40.0), "g_w:tdarr": (0.5 + 12 * night, 30.0)}
                hrows += [(ts, k, round(a, 3), round(m, 3), round(a * 360, 3), 360) for k, (a, m) in vals.items()]
                if now - ts < 90 * 86400:
                    cu = 33.9e12 - (now - ts) / 86400 * 41e9
                    hrows += [(ts, "cap_used:array", cu, cu, cu * 360, 360), (ts, "cap_size:array", 42e12, 42e12, 42e12 * 360, 360),
                              (ts, "cap_used:cache", 1.1e12, 1.3e12, 1.1e12 * 360, 360), (ts, "cap_size:cache", 2e12, 2e12, 2e12 * 360, 360)]
            store.db.executemany("INSERT OR REPLACE INTO hourly(ts,key,avg,max,sum,n) VALUES (?,?,?,?,?,?)", hrows)
            store.db.commit()

    def __init__(self) -> None:
        self.state = {n: "running" for n, _, _ in CONTAINERS}
        self.state["old-minecraft"] = "exited"
        self.limits: dict[str, float] = {}
        self.mem_limits: dict[str, int] = {}
        self.parity_pos = 0.43
        self.plex_pos = 0.31
        self.net_tot = [8.1e12, 2.3e12]

    # ------------------------------------------------------------------ Hilfen
    def host(self) -> dict:
        if os.environ.get("NP_DEMO_KIND") == "linux":
            return {"name": os.environ.get("NP_DEMO_NAME", "homeserver"), "unraid": None, "kind": "linux", "os": "Debian GNU/Linux 12 (bookworm)",
                    "kernel": "6.1.0-28-amd64", "cpu_model": "Intel(R) Core(TM) i5-12500", "boot_ts": time.time() - 86400 * 9, "rapl": True}
        return {"name": os.environ.get("NP_DEMO_NAME", "Tower"), "unraid": "7.0.1", "kind": "unraid", "kernel": "6.6.78-Unraid", "cpu_model": "12th Gen Intel(R) Core(TM) i9-12900K",
                "boot_ts": T0 - 86400 * 12.4, "rapl": True}

    @staticmethod
    def cid(name: str) -> str:
        return (name.encode().hex() * 8)[:64]

    def _proc(self, pid, name, cpu, mem, cmd="", r=0, w=0, eta=None, nice=0):
        p = {"pid": pid, "ppid": 1, "name": name, "cmd": cmd or name, "ctime": T0 - pid * 13, "cpu": round(cpu, 1),
             "mem": int(mem), "nice": nice, "read_bps": int(r), "write_bps": int(w),
             "kthread": False, "cid": None, "self": False}
        if eta:
            p["eta"] = eta
        return p

    def _scale(self, name: str, cpu: float) -> float:
        if self.state.get(name) != "running":
            return 0.0
        lim = self.limits.get(name)
        return min(cpu, lim * 100) if lim else cpu

    # ------------------------------------------------------------------ schnelle Daten
    def fast(self) -> dict:
        self.parity_pos = min(0.999, self.parity_pos + 0.00004)
        self.plex_pos = min(0.99, self.plex_pos + 0.0004)
        ncpu = 24
        plex = self._scale("plex", _w(310, 60, 20, 25))
        tdarr = self._scale("tdarr", _w(680, 80, 45, 40))
        immich = self._scale("immich", _w(90, 70, 30, 20))
        nextcloud = self._scale("nextcloud", _w(14, 10, 25, 5))
        sab = self._scale("sabnzbd", _w(45, 40, 15, 10))
        ha = self._scale("homeassistant", _w(6, 2, 10, 1))
        maria = self._scale("mariadb", _w(8, 5, 12, 2))
        radarr = self._scale("radarr", _w(3, 2, 30, 1))
        me = self._scale("nas-pulse", _w(2.5, 0.5, 10, 0.3))
        vw = self._scale("vaultwarden", 0.2)
        groups_spec = [
            ("container", "plex", [self._proc(4101, "Plex Transcoder", plex, 900e6, "/usr/lib/plexmediaserver/Plex Transcoder -codec:0 hevc ... -vf scale=1920:1080",
                                              r=_w(4.5e6, 1e6, 10), eta={"file": "Dune.Part.Two.2024.2160p.mkv", "progress": round(self.plex_pos * 100, 1),
                                                                          "eta_s": int((1 - self.plex_pos) * 9800), "rate_bps": 4.4e6, "gpu": False}),
                                   self._proc(4011, "Plex Media Server", self._scale("plex", 6), 1.4e9)]),
            ("container", "tdarr", [self._proc(5120, "ffmpeg", tdarr, 1.1e9, "ffmpeg -i /media/tv/Severance.S02E03.mkv -c:v libx265 -crf 22 ...",
                                               r=_w(12e6, 3e6, 10), w=_w(6e6, 2e6, 10), eta={"file": "Severance.S02E03.mkv", "progress": 62.4, "eta_s": 1260, "rate_bps": 1.2e7}),
                                    self._proc(5101, "Tdarr_Node", self._scale("tdarr", 2), 300e6)]),
            ("container", "immich", [self._proc(6201, "python", immich, 2.6e9, "python -m immich_ml"),
                                     self._proc(6101, "node", self._scale("immich", 8), 700e6, "node /usr/src/app/dist/main")]),
            ("container", "nextcloud", [self._proc(7101, "php-fpm", nextcloud, 350e6, "php-fpm: pool www")]),
            ("container", "sabnzbd", [self._proc(7301, "par2", sab, 120e6, "par2 r Movie.par2", r=_w(40e6, 20e6, 15), w=_w(10e6, 5e6, 15))]),
            ("container", "homeassistant", [self._proc(7401, "python3", ha, 600e6, "python3 -m homeassistant --config /config")]),
            ("container", "mariadb", [self._proc(7501, "mariadbd", maria, 800e6)]),
            ("container", "radarr", [self._proc(7601, "Radarr", radarr, 450e6, "/app/radarr/bin/Radarr -nobrowser")]),
            ("container", "nas-pulse", [self._proc(7701, "python", me, 90e6, "python -m app.main")]),
            ("container", "vaultwarden", [self._proc(7801, "vaultwarden", vw, 40e6)]),
            ("vm", "Windows11", [self._proc(8001, "qemu-system-x86_64", _w(45, 30, 50, 8), 8.4 * GB, "qemu-system-x86_64 -name guest=Windows11,debug-threads=on ...")]),
            ("system", "shfs", [self._proc(3001, "shfs", _w(55, 15, 20, 8), 80e6, "/usr/local/bin/shfs /mnt/user -disks 31 ...", r=_w(30e6, 10e6, 8), w=_w(12e6, 5e6, 8))]),
            ("system", "smbd", [self._proc(3101, "smbd", _w(22, 10, 15, 5), 60e6, "/usr/sbin/smbd -D", r=_w(2e6, 1e6, 9), w=_w(85e6, 20e6, 9))]),
            ("kernel", "unraidd", [self._proc(201, "unraidd0", _w(18, 4, 25, 3), 0, r=_w(180e6, 15e6, 20))]),
            ("kernel", "kworker", [self._proc(301, "kworker/u48:2", _w(6, 3, 10, 2), 0)]),
            ("system", "Unraid WebGUI", [self._proc(3201, "php-fpm", _w(2, 1, 10, 0.5), 50e6), self._proc(3202, "nginx", 0.4, 20e6), self._proc(3203, "emhttpd", 0.6, 30e6)]),
            ("system", "dockerd", [self._proc(2101, "dockerd", 1.8, 140e6)]),
        ]
        groups, procs = [], []
        for kind, gid, plist in groups_spec:
            key_id = self.cid(gid) if kind == "container" else gid
            g = {"key": f"{kind}:{key_id}", "kind": kind, "id": key_id, "name": gid, "nprocs": len(plist), "procs": plist,
                 "explanations": [], "gpu": False,
                 "cpu": round(sum(p["cpu"] for p in plist) / ncpu, 2), "cpu_cores": round(sum(p["cpu"] for p in plist) / 100, 2),
                 "mem": sum(p["mem"] for p in plist), "read_bps": sum(p["read_bps"] for p in plist), "write_bps": sum(p["write_bps"] for p in plist)}
            for p in plist:
                p["group"], p["group_name"] = g["key"], gid
                p["kthread"] = kind == "kernel"
                if kind == "container":
                    p["cid"] = key_id
                if p["cpu"] >= 15 or p["read_bps"] + p["write_bps"] > 5e6:
                    for e in match_rules(p, g):
                        if p.get("eta"):
                            e.update(progress=p["eta"]["progress"], eta_s=p["eta"]["eta_s"], file=p["eta"]["file"])
                        e.update(proc=p["name"], pid=p["pid"], ctime=p["ctime"])
                        g["explanations"].append(e)
                        break
            groups.append(g)
            procs.extend(plist)
        busy = sum(p["cpu"] for p in procs)
        total = min(100.0, busy / ncpu + random.uniform(0, 2))
        # CPU-Kerne: E-Cores stärker (Tdarr-Worker), P-Cores verteilt
        cores = []
        temp = min(100.0, 62 + total * 0.48 + random.uniform(-1, 1))
        for i in range(8):
            cores.append({"id": i, "core_id": i * 4, "type": "P", "temp": round(min(100, temp - random.uniform(0, 6))),
                          "cpus": [{"n": i * 2, "pct": round(min(100, total * 0.85 + random.uniform(-12, 12)), 1), "mhz": int(4700 + random.uniform(-300, 150))},
                                   {"n": i * 2 + 1, "pct": round(min(100, total * 0.95 + random.uniform(-10, 12)), 1), "mhz": int(4700 + random.uniform(-300, 150))}]})
        for j in range(8):
            cores.append({"id": 8 + j, "core_id": 32 + j, "type": "E", "temp": round(min(100, temp - 4 + random.uniform(-2, 2))),
                          "cpus": [{"n": 16 + j, "pct": round(min(100, total * 1.15 + random.uniform(-6, 15)), 1), "mhz": int(3700 + random.uniform(-200, 50))}]})
        throttling = temp >= 98.5
        pkg = 28 + total * 1.6 + random.uniform(-3, 3)
        memu = _w(42.7, 1.2, 45, 0.15) * GB  # belegter RAM schwankt leicht
        self.net_tot[0] += 95e6 * 2
        self.net_tot[1] += 22e6 * 2
        out = {
            "sensors": {
                "cpu_temp": round(temp, 1), "cpu_crit": 100.0, "core_temps": {},
                "chips": [
                    {"chip": "coretemp", "kind": "cpu", "temps": [{"label": "Package id 0", "temp": round(temp, 1), "crit": 100, "max": 80}] +
                     [{"label": f"Core {c['core_id']}", "temp": c["temp"], "crit": 100, "max": 80} for c in cores]},
                    {"chip": "nvme", "kind": "nvme", "temps": [{"label": "Composite", "temp": round(_w(48, 3, 60, 1), 1), "crit": 84.8, "max": 81.8}]},
                    {"chip": "nct6798", "kind": "board", "temps": [{"label": "SYSTIN", "temp": 36.0, "crit": None, "max": None},
                                                                     {"label": "PCH_CHIP_TEMP", "temp": 54.0, "crit": None, "max": None}]},
                ],
                "fans": [{"chip": "nct6798", "label": "CPU_FAN", "rpm": int(_w(1650, 120, 20, 30))},
                         {"chip": "nct6798", "label": "SYS_FAN1", "rpm": 980}, {"chip": "nct6798", "label": "SYS_FAN2", "rpm": 1010},
                         {"chip": "nct6798", "label": "SYS_FAN3", "rpm": 0}],
            },
            "cpu": {"total": round(total, 1), "user": round(total * 0.8, 1), "system": round(total * 0.12, 1),
                    "iowait": round(_w(9, 6, 40, 2), 1), "steal": 0.0, "load": [round(busy / 100, 2), round(busy / 105, 2), round(busy / 110, 2)],
                    "mhz_avg": 4351, "mhz_max": 4851, "threads": 24, "cores_phys": 16, "hybrid": True, "cores": cores,
                    "throttling": throttling, "throttle_delta": 3 if throttling else 0, "throttle_total": 1873, "last_throttle_ts": time.time() - 4},
            "mem": {"total": 64 * GB, "available": 64 * GB - memu, "used": memu, "percent": round(memu / (64 * GB) * 100, 1), "cached": 18 * GB, "shmem": 1.1 * GB,
                    "zfs_arc": 8.2 * GB, "swap_total": 0, "swap_used": 0, "swap_percent": 0.0},
            "power": {"zones": [{"name": "package-0", "top": True, "watts": round(pkg, 1)}, {"name": "core", "top": False, "watts": round(pkg * 0.82, 1)},
                                {"name": "uncore", "top": False, "watts": round(_w(2.5, 1.5, 20), 1)}],
                      "cpu_package": round(pkg, 1), "rapl_available": True, "rapl_readable": True},
            "ifaces": [
                {"name": "eth0", "up": True, "speed_mbps": 2500, "mtu": 1500, "rx_bps": int(_w(95e6, 20e6, 15)), "tx_bps": int(_w(22e6, 8e6, 20)),
                 "rx_total": int(self.net_tot[0]), "tx_total": int(self.net_tot[1]), "util_pct": None, "errors": 0, "drops": 12,
                 "ips": ["192.168.1.10"], "virtual": False},
                {"name": "br0", "up": True, "speed_mbps": 0, "mtu": 1500, "rx_bps": int(_w(94e6, 20e6, 15)), "tx_bps": int(_w(21e6, 8e6, 20)),
                 "rx_total": int(self.net_tot[0]), "tx_total": int(self.net_tot[1]), "util_pct": None, "errors": 0, "drops": 0,
                 "ips": ["192.168.1.10"], "virtual": False},
                {"name": "wg0", "up": True, "speed_mbps": 0, "mtu": 1420, "rx_bps": int(_w(40e3, 30e3, 10)), "tx_bps": int(_w(1.9e6, 1e6, 10)),
                 "rx_total": 4e9, "tx_total": 9e10, "util_pct": None, "errors": 0, "drops": 0, "ips": ["10.253.0.1"], "virtual": False},
                {"name": "docker0", "up": True, "speed_mbps": 10000, "mtu": 1500, "rx_bps": 120000, "tx_bps": 340000, "rx_total": 1e9, "tx_total": 2e9,
                 "util_pct": 0.1, "errors": 0, "drops": 0, "ips": ["172.17.0.1"], "virtual": True},
            ],
            "diskio": [
                {"name": "sdb", "read_bps": int(_w(182e6, 10e6, 20)), "write_bps": 0, "util": 97.0},
                {"name": "sdc", "read_bps": int(_w(181e6, 10e6, 20)), "write_bps": int(_w(3e6, 2e6, 9)), "util": 98.0},
                {"name": "sdd", "read_bps": int(_w(180e6, 10e6, 20)), "write_bps": 0, "util": 96.0},
                {"name": "sde", "read_bps": int(_w(183e6, 10e6, 20)), "write_bps": int(_w(80e6, 15e6, 9)), "util": 99.0},
                {"name": "nvme0n1", "read_bps": int(_w(60e6, 30e6, 12)), "write_bps": int(_w(25e6, 10e6, 9)), "util": 14.0},
            ],
            "procs": {"groups": groups, "procs": procs, "nprocs": 612},
        }
        for nic in out["ifaces"]:  # wie der echte Collector: Auslastung aus Leitungsgeschwindigkeit
            if nic["speed_mbps"]:
                nic["util_pct"] = round(max(nic["rx_bps"], nic["tx_bps"]) * 8 / (nic["speed_mbps"] * 1e6) * 100, 1)
        return out

    def containers(self) -> list[dict]:
        out = []
        now = time.time()
        cpu = {"plex": 13.2, "tdarr": 28.5, "immich": 4.1, "nextcloud": 0.6, "sabnzbd": 1.9, "homeassistant": 0.3, "mariadb": 0.4,
               "radarr": 0.1, "nas-pulse": 0.1, "vaultwarden": 0.0}
        mem = {"plex": 2.1, "tdarr": 1.4, "immich": 3.2, "nextcloud": 0.4, "sabnzbd": 0.3, "homeassistant": 0.6, "mariadb": 0.8,
               "radarr": 0.45, "nas-pulse": 0.09, "vaultwarden": 0.04}
        for name, image, icon in CONTAINERS:
            st = self.state[name]
            run = st == "running"
            out.append({
                "id": self.cid(name), "short": self.cid(name)[:12], "name": name, "image": image, "state": st,
                "status": "Up 12 days" if run else ("Paused" if st == "paused" else "Exited (1) 3 days ago"),
                "health": "healthy" if name in ("immich", "vaultwarden") else None, "icon": icon,
                "webui": "http://[IP]:[PORT:32400]/web" if name == "plex" else None, "created": now - 86400 * 200,
                "started_at": now - 86400 * 12 if run else None, "finished_at": None, "exit_code": 0 if run else 1,
                "restart_count": 7 if name == "old-minecraft" else 0, "oom_killed": False,
                "privileged": name in ("homeassistant",), "network_mode": "host" if name in ("plex", "homeassistant", "nas-pulse") else "bridge",
                "nano_cpus": int(self.limits.get(name, 0) * 1e9), "cpuset": "", "mem_limit_cfg": self.mem_limits.get(name, 0), "cap_add": [],
                "devices": ["/dev/dri"] if name in ("plex", "tdarr") else [], "user": "root",
                "docker_sock": name == "nas-pulse", "ports": [] if name in ("plex", "homeassistant", "nas-pulse") else
                [{"ip": "0.0.0.0", "public": 3306, "private": 3306, "proto": "tcp"}] if name == "mariadb" else
                [{"ip": "0.0.0.0", "public": 8080 + len(name), "private": 80, "proto": "tcp"}],
                "image_created": now - 86400 * (900 if name == "old-minecraft" else 40), "self": name == "nas-pulse",
                "cpu": round(cpu.get(name, 0) * random.uniform(0.8, 1.2), 2) if run else 0, "mem": int(mem.get(name, 0) * GB) if run else 0,
                "mem_limit": self.mem_limits.get(name) or 64 * GB, "net_rx_bps": int(random.uniform(1e4, 2e5)) if run else 0,
                "net_tx_bps": int(random.uniform(1e4, 3e6 if name == "plex" else 2e5)) if run else 0,
                "blk_r_bps": 0, "blk_w_bps": 0, "pids": 20 if run else 0,
            })
        out.sort(key=lambda c: (c["state"] != "running", -c["cpu"]))
        return out

    def smart(self, devices: list[dict]) -> dict:
        """SMART wie aus /var/local/emhttp/smart: disk3 hat ein paar wiederzugewiesene Sektoren und CRC-Fehler."""
        base = {"parity": {"realloc": 0, "pending": 0, "offline_unc": 0, "uncorrect": 0, "crc": 0, "hours": 21_430, "health": "PASSED"},
                "disk1": {"realloc": 0, "pending": 0, "offline_unc": 0, "uncorrect": 0, "crc": 0, "hours": 21_428, "health": "PASSED"},
                "disk2": {"realloc": 0, "pending": 0, "offline_unc": 0, "uncorrect": 0, "crc": 0, "hours": 15_102, "health": "PASSED"},
                "disk3": {"realloc": 16, "pending": 0, "offline_unc": 0, "uncorrect": 0, "crc": 3, "hours": 38_911, "health": "PASSED"},
                "cache": {"wear": 7, "media_err": 0, "spare": 100, "hours": 9_870, "unsafe": 21, "crit_warn": 0}}
        return {d["name"]: base[d["name"]] for d in devices if d["name"] in base}

    @staticmethod
    def wakes() -> list[dict]:
        now = time.time()
        return [{"ts": round(now - h * 3600), "disk": d, "by": by} for h, d, by in
                [(30, "disk3", ["plex"]), (26, "disk2", ["Mover"]), (20, "disk3", ["plex", "sabnzbd"]), (9, "disk2", ["immich"]),
                 (6.5, "disk3", ["tdarr"]), (2.2, "disk2", [])]]

    def slow(self) -> dict:
        total_kb = 18 * 10**9
        phase = int(time.time() // 300) % 3
        pos = int(total_kb * self.parity_pos)
        out = {
            "ups": {"source": "apcupsd", "model": "Back-UPS RS 900MI", "status": "ONLINE", "load_pct": round(_w(31, 4, 30, 1), 1),
                    "watts": round(_w(168, 25, 30, 4), 1), "nominal_watts": 540, "battery_pct": 100.0, "runtime_min": 14.5, "line_v": 231.0},
            "gpus": {"gpus": [{"vendor": "intel", "name": "INTEL GPU (card0)", "util": 0, "util_is_estimate": True, "mhz": 300, "max_mhz": 1550, "procs": []}]},
            "unraid": {
                "name": "Tower", "version": "7.0.1", "array_state": "STARTED", "fs_state": "Started",
                "num_disabled": 0, "num_invalid": 0, "num_missing": 0,
                "parity": {"active": True, "paused": False, "action": "check P", "label": L("Paritätsprüfung", "Parity check"), "pct": round(self.parity_pos * 100, 2),
                           "speed_bps": 181_000_000, "eta_s": int((1 - self.parity_pos) * total_kb * 1024 / 181e6), "errors": 0,
                           "last_check_ts": time.time() - 86400 * 34, "last_errors": 0, "last_exit": "0"},
                "devices": [
                    {"name": "parity", "device": "sdb", "id": "WDC_WD180EDGZ-11B2DA0_3GHK1ABC", "type": "Parity", "status": "DISK_OK", "color": "green-on",
                     "temp": 44.0, "spun_down": False, "errors": 0, "size": 0, "free": 0, "rotational": True, "fs": None},
                    {"name": "disk1", "device": "sdc", "id": "WDC_WD180EDGZ-11B2DA0_3GHK2DEF", "type": "Data", "status": "DISK_OK", "color": "green-on",
                     "temp": 46.0, "spun_down": False, "errors": 0, "size": 18 * 10**12, "free": 2.1 * 10**12, "rotational": True, "fs": "xfs"},
                    {"name": "disk2", "device": "sdd", "id": "ST16000NM001G-2KK103_ZL2ABCD", "type": "Data", "status": "DISK_OK", "color": "green-on",
                     "temp": None if phase == 0 else 51.0, "spun_down": phase == 0, "errors": 0, "size": 16 * 10**12, "free": 5.4 * 10**12, "rotational": True, "fs": "xfs"},
                    {"name": "disk3", "device": "sde", "id": "ST8000VN004-2M2101_WSD1XYZ", "type": "Data", "status": "DISK_OK", "color": "green-on",
                     "temp": None if phase != 2 else 56.0, "spun_down": phase != 2, "errors": 3, "size": 8 * 10**12, "free": 0.6 * 10**12, "rotational": True, "fs": "xfs"},
                    {"name": "cache", "device": "nvme0n1", "id": "Samsung_SSD_980_PRO_2TB_S6B0NX0R", "type": "Cache", "status": "DISK_OK", "color": "green-on",
                     "temp": 48.0, "spun_down": False, "errors": 0, "size": 2 * 10**12, "free": 0.9 * 10**12, "rotational": False, "fs": "btrfs"},
                    {"name": "flash", "device": "sda", "id": "SanDisk_Cruzer_Fit", "type": "Flash", "status": "DISK_OK", "color": "green-on",
                     "temp": None, "spun_down": False, "errors": 0, "size": 32 * 10**9, "free": 30 * 10**9, "rotational": False, "fs": "vfat"},
                ]},
            **({"unraid": self.linux_storage()} if os.environ.get("NP_DEMO_KIND") == "linux" else {}),
            "connections": {
                "listen": [{"proto": "tcp", "port": p, "ip": "0.0.0.0", "pid": 100 + p, "proc": n} for p, n in
                           [(22, "sshd"), (80, "nginx"), (111, "rpcbind"), (443, "nginx"), (445, "smbd"), (3306, "docker-proxy"),
                            (8096, "jellyfin"), (8765, "python"), (32400, "Plex Media Server")]] +
                          [{"proto": "udp", "port": 1900, "ip": "0.0.0.0", "pid": 4011, "proc": "Plex Media Server"},
                           {"proto": "udp", "port": 51820, "ip": "0.0.0.0", "pid": None, "proc": None}],
                "established": 143, "smb_clients": [{"ip": "192.168.1.23", "conns": 2}], "nfs_clients": [], "ssh_sessions": ["192.168.1.23"],
                "top_remote": [{"ip": "192.168.1.23", "conns": 14}, {"ip": "192.168.1.31", "conns": 9}, {"ip": "84.112.7.19", "conns": 3}],
            },
        }
        if out["unraid"].get("kind") != "linux":  # Hitzegrenzen wie Unraid ohne eigene Einstellungen: HDD 45/55, SSD 60/70
            from .collectors import disk_temp_limits, temp_state
            for d in out["unraid"]["devices"]:
                hot, mx = disk_temp_limits({"id": d["id"], "rotational": "1" if d["rotational"] else "0"}, {}, {})
                d.update(temp_hot=hot, temp_max=mx, temp_state=temp_state(d["temp"], hot, mx))
        return out

    @staticmethod
    def linux_storage() -> dict:
        def disk(n, i, t, tmp, sz, rot):
            return {"name": n, "device": n, "id": i, "type": t, "status": "DISK_OK", "color": None, "temp": tmp,
                    "spun_down": False, "errors": 0, "size": sz, "free": None, "rotational": rot, "fs": None}

        def vol(k, n, fs, src, sz, used):
            return {"key": k, "name": n, "fs": fs, "source": src, "size": sz, "used": used, "free": sz - used, "network": False}
        return {"kind": "linux", "name": "homeserver", "version": None, "os": "Debian GNU/Linux 12 (bookworm)", "array_state": None, "fs_state": None,
                "num_disabled": 0, "num_invalid": 0, "num_missing": 0,
                "parity": {"active": False, "paused": False, "action": "", "label": None, "pct": None, "speed_bps": None, "eta_s": None,
                           "errors": None, "last_check_ts": None, "last_errors": 0, "last_exit": None},
                "devices": [disk("nvme0n1", "Samsung_SSD_980_1TB_S64ANX0T", "NVMe", 41.0, 10**12, False),
                            disk("sda", "WDC_WD80EFZZ-68BTXN0_WD-CA1B2C3D", "HDD", 38.0, 8 * 10**12, True),
                            disk("sdb", "WDC_WD80EFZZ-68BTXN0_WD-CA4E5F6G", "HDD", 39.0, 8 * 10**12, True)],
                "volumes": [vol("root", "/", "ext4", "/dev/nvme0n1p2", 980 * 10**9, 212 * 10**9),
                            vol("srv_daten", "/srv/daten", "btrfs", "/dev/sda", 8 * 10**12, int(5.1 * 10**12))],
                "rootfs": True, "ts": time.time()}

    def internet(self) -> dict:
        lat = round(_w(13, 3, 30, 2), 1)
        return {"online": True, "latency_ms": lat, "loss_pct": 0.0, "checked_ts": time.time(), "dns_ms": 4.2, "public_ip": "203.0.113.47",
                "gateway": {"ip": "192.168.1.1", "ms": 0.4},
                "targets": [{"host": "1.1.1.1", "ms": lat, "ok": True, "loss_pct": 0}, {"host": "8.8.8.8", "ms": lat + 1.4, "ok": True, "loss_pct": 0},
                            {"host": "9.9.9.9", "ms": lat + 3.1, "ok": True, "loss_pct": 0}],
                "outages": [{"start": time.time() - 86400 * 2.3, "end": time.time() - 86400 * 2.3 + 184, "dur_s": 184}], "outage_since": None}

    def security(self) -> dict:
        # Texte als (Deutsch, Englisch); die ID bleibt der deutsche Titel, damit sie nicht von der Sprache abhängt
        def f(sev, cat, title, detail=("", ""), fix=("", "")):
            return {"id": title[0], "severity": sev, "category": cat, "title": L(*title), "detail": L(*detail), "fix": L(*fix)}
        findings = [
            f("crit", "health", ("CPU an der Temperaturgrenze (100 °C)", "CPU at its temperature limit (100 °C)"),
              ("Die CPU drosselt ihren Takt, um sich zu schützen – Leistung geht verloren.",
               "The CPU is throttling its clock to protect itself – performance is lost."),
              ("Kühler/Wärmeleitpaste prüfen, Power-Limits (PL1/PL2) im BIOS senken, Dauerlast-Verursacher drosseln.",
               "Check the cooler/thermal paste, lower the power limits (PL1/PL2) in the BIOS, throttle whatever causes the sustained load.")),
            f("crit", "health", ("Lese-/Schreibfehler auf disk3", "Read/write errors on disk3"),
              ("3 Fehler (ST8000VN004-2M2101_WSD1XYZ)", "3 errors (ST8000VN004-2M2101_WSD1XYZ)"),
              ("SMART-Bericht prüfen, Kabel tauschen; Platte ggf. ersetzen.", "Check the SMART report, swap the cable; replace the disk if needed.")),
            f("warn", "security", ("WebGUI ohne HTTPS", "WebGUI without HTTPS"),
              ("Das Root-Passwort wird beim Login unverschlüsselt übertragen.", "The root password is sent unencrypted when you log in."),
              ("Einstellungen → Verwaltungszugriff → SSL/TLS verwenden: Ja.", "Settings → Management Access → Use SSL/TLS: Yes.")),
            f("warn", "security", ("Port 3306 offen: MySQL/MariaDB", "Port 3306 open: MySQL/MariaDB"),
              ("Lauscht auf allen Netzwerkschnittstellen (Prozess: docker-proxy).", "Listening on all network interfaces (process: docker-proxy)."),
              ("Port-Mapping entfernen, wenn nur Container darauf zugreifen.", "Remove the port mapping if only containers access it.")),
            f("warn", "security", ("1 öffentliche Freigabe(n)", "1 public share(s)"),
              ("Jeder im Netz darf lesen UND schreiben: isos", "Anyone on the network can read AND write: isos"),
              ("Freigaben → isos → SMB-Sicherheit: 'Secure' oder 'Private'.", "Shares → isos → SMB Security: 'Secure' or 'Private'.")),
            f("warn", "security", ("SSH ist aktiviert (mit Passwort-Login)", "SSH is enabled (with password login)"),
              ("SSH ist ok im LAN. Passwort-Logins sind anfällig für Brute-Force.", "SSH is fine on the LAN. Password logins are vulnerable to brute force."),
              ("SSH-Schlüssel einrichten und PasswordAuthentication no setzen.", "Set up SSH keys and set PasswordAuthentication no.")),
            f("warn", "health", ("disk3 ist heiß: 56 °C", "disk3 is hot: 56 °C"), ("Grenzwert 55 °C", "Limit 55 °C"),
              ("Gehäuselüftung prüfen.", "Check the case ventilation.")),
            f("warn", "health", ("Container in Neustart-Schleife", "Container in a restart loop"), ("old-minecraft (7×)", "old-minecraft (7×)"),
              ("Logs des Containers prüfen.", "Check the container's logs.")),
            f("warn", "security", ("1 Container mit 'Privileged'-Modus", "1 container in 'Privileged' mode"),
              ("Diese Container haben vollen Zugriff auf den Host: homeassistant", "These containers have full access to the host: homeassistant"),
              ("Nur dort aktiv lassen, wo nötig.", "Only keep it enabled where needed.")),
            f("info", "security", ("1 Container-Images älter als 1 Jahr", "1 container image(s) older than 1 year"),
              ("old-minecraft (900 Tage)", "old-minecraft (900 days)"), ("Docker → 'Nach Updates suchen'.", "Docker → 'Check for Updates'.")),
            f("info", "security", ("11 offene Ports auf allen Schnittstellen", "11 open ports on all interfaces"),
              ("Diese Dienste sind von jedem Gerät im LAN erreichbar.", "These services are reachable from every device on the LAN."),
              ("Im Router prüfen, dass KEINE Portweiterleitungen auf den Server zeigen.", "Check in the router that NO port forwards point to the server.")),
            f("info", "security", ("Aktive SSH-Sitzung von 192.168.1.23", "Active SSH session from 192.168.1.23"), ("", ""),
              ("Wenn du das nicht bist: Verbindung prüfen.", "If that isn't you: check the connection.")),
            f("ok", "security", ("Keine fehlgeschlagenen Logins aus dem Internet", "No failed logins from the internet")),
        ]
        return {"score": 52, "health_score": 42, "checked_ts": time.time(), "findings": findings}

    def logs(self, cid: str) -> str:
        return "\n".join(L(f"2026-12-13T10:{i:02d}:00Z [info] Demo-Logzeile {i} für Container {cid[:12]}",
                           f"2026-12-13T10:{i:02d}:00Z [info] Demo log line {i} for container {cid[:12]}") for i in range(40))

    def container_action(self, cid: str, action: str, cpus, mem=None) -> str:
        name = next((n for n, _, _ in CONTAINERS if self.cid(n) == cid), None)
        if not name:
            raise RuntimeError(L("Container unbekannt", "Unknown container"))
        if action == "stop":
            self.state[name] = "exited"
            return action_done(action)
        if action in ("start", "restart", "unpause"):
            self.state[name] = "running"
            return action_done(action)
        if action == "pause":
            self.state[name] = "paused"
            return action_done(action)
        if action == "limit":
            self.limits[name] = float(cpus)
            return cpu_limited(cpus)
        if action == "unlimit":
            self.limits.pop(name, None)
            return L("CPU-Begrenzung aufgehoben", "CPU limit removed")
        if action == "memlimit":
            if int(mem or 0) < 64 * 1024 ** 2:
                raise RuntimeError(L("Mindestens 64 MB", "At least 64 MB"))
            self.mem_limits[name] = int(mem)
            return mem_limited(f"{int(mem) / 1024 ** 3:.1f} GB")
        if action == "memunlimit":
            self.mem_limits.pop(name, None)
            return L("RAM-Begrenzung aufgehoben", "RAM limit removed")
        raise RuntimeError(L("Unbekannte Aktion", "Unknown action"))


# ---------------------------------------------------------------- UniFi (Demo)
# Gerätenamen als Txt (Deutsch, Englisch), aufgelöst mit str() in demo_unifi(); die Logik nutzt die festen Kürzel
_UDEV = [  # Kürzel, Name, Modell, Art, IP, Firmware, Update?, Grund-CPU, RAM
    ("udm", "Dream Machine", "UDM", "gateway", "192.168.1.1", "4.1.13", False, 14, 61),
    ("sw_office", Txt("Switch Büro", "Switch Office"), "USW-Lite-8-PoE", "switch", "192.168.1.20", "7.1.26", True, 4, 38),
    ("sw_living", Txt("Switch Wohnzimmer", "Switch Living Room"), "USW-Flex-Mini", "switch", "192.168.1.21", "2.1.6", False, 2, 30),
    ("ap_living", Txt("AP Wohnzimmer", "AP Living Room"), "U6-Lite", "ap", "192.168.1.30", "6.6.77", False, 9, 52),
    ("ap_upstairs", Txt("AP Obergeschoss", "AP Upstairs"), "U6-Pro", "ap", "192.168.1.31", "6.6.77", False, 11, 49),
    ("ap_garden", Txt("AP Garten", "AP Garden"), "U6-Mesh", "ap", "192.168.1.32", "6.6.65", True, 0, 0),
]
_UCL = [(Txt("Fernseher Wohnzimmer", "Living Room TV"), "WIRELESS", 4.1e6), ("Server (Tower)", "WIRED", 2.6e6), ("Laptop", "WIRELESS", 1.1e6),
        ("iPhone", "WIRELESS", 3.2e5), (Txt("Spielkonsole", "Game Console"), "WIRED", 2.4e5), ("Pixel 9", "WIRELESS", 1.4e5),
        (Txt("Drucker", "Printer"), "WIRELESS", 0), ("Home Assistant", "WIRED", 6.0e4), (Txt("Saugroboter", "Robot Vacuum"), "WIRELESS", 2.0e3),
        (Txt("Sonos Küche", "Sonos Kitchen"), "WIRELESS", 1.2e4)]


def demo_unifi() -> dict:
    t = time.time()
    hour = time.localtime(t).tm_hour + time.localtime(t).tm_min / 60
    evening = max(0.0, math.sin((hour - 14) / 10 * math.pi)) if 14 <= hour <= 24 else 0.0
    garden_down = int(t // 900) % 4 == 3  # alle Stunde 15 Minuten weg – zeigt die Ausfall-Darstellung
    rnd = random.Random(int(t // 30))
    devices, ids = [], {}
    per_key = {"ap_living": 11, "ap_upstairs": 9, "ap_garden": 0 if garden_down else 3, "sw_office": 6, "sw_living": 4, "udm": 2}
    for i, (key, name, model, kind, ip, fw, upd, cpu, mem) in enumerate(_UDEV):
        down = key == "ap_garden" and garden_down
        did = f"demo-{i}"
        ids[key] = did
        devices.append({"id": did, "name": str(name), "model": model, "kind": kind, "state": "OFFLINE" if down else "ONLINE",
                        "state_txt": "offline" if down else "online", "ip": ip, "mac": f"74:ac:b9:00:00:{i:02x}", "fw": fw, "fw_update": upd,
                        "uptime": None if down else int(86400 * (12 - i) + t % 86400), "cpu": None if down else round(cpu + rnd.uniform(-2, 6) + 8 * evening, 1),
                        "mem": None if down else round(mem + rnd.uniform(-1, 1), 1), "load": None if down else round(0.2 + rnd.random() * 0.6, 2),
                        "tx_bps": None if down else int((0.4 + 8 * evening) * 1e6 * rnd.uniform(0.6, 1.3)),
                        "rx_bps": None if down else int((2 + 60 * evening) * 1e6 * rnd.uniform(0.6, 1.3)),
                        "radios": [] if kind != "ap" or down else [{"ghz": 2.4, "retries": round(rnd.uniform(3, 14), 1)}, {"ghz": 5, "retries": round(rnd.uniform(1, 6), 1)}],
                        "clients": per_key.get(key, 0)})
    gw = devices[0]
    top = []
    for name, typ, base in _UCL:
        rate = int(base * (0.3 + 1.4 * evening) * rnd.uniform(0.5, 1.5))
        top.append({"name": str(name), "ip": f"192.168.1.{100 + len(top)}", "type": typ, "rate": rate, "total": int(base * 9000 + len(top) * 3e8),
                    "ssid": L("Zuhause", "Home") if typ == "WIRELESS" else None, "signal": rnd.randint(-72, -45) if typ == "WIRELESS" else None,
                    "satisfaction": rnd.randint(78, 100)})
    top.sort(key=lambda x: (-x["rate"], -x["total"]))
    total = sum(per_key.values())
    return {"enabled": True, "ok": True, "error": None, "ts": t, "version": "9.4.19", "site": "Default", "classic": True, "console": "https://192.168.1.1/proxy/network",
            "devices": devices,
            "wan": {"rx_bps": gw["rx_bps"], "tx_bps": gw["tx_bps"], "isp": "Demo-Provider", "latency_ms": rnd.randint(7, 14),
                    "down_mbps": 940.2, "up_mbps": 98.7, "drops": 1, "status": "ok"},
            "summary": {"online": sum(d["state"] == "ONLINE" for d in devices), "total": len(devices),
                        "down": [d["name"] for d in devices if d["state"] == "OFFLINE"], "updates": sum(d["fw_update"] for d in devices)},
            "clients": {"total": total, "wired": 12, "wireless": total - 13, "vpn": 1, "top": top, "rates": True}}


def demo_modem() -> dict:
    t = time.time()
    rnd = random.Random(int(t // 60))
    rx = round(-15.6 + rnd.uniform(-0.15, 0.15), 2)
    return {"enabled": True, "ok": True, "error": None, "ts": t, "kind": "sagemcom", "url": "http://192.168.1.1",
            "rx_dbm": rx, "tx_dbm": round(7.9 + rnd.uniform(-0.3, 0.3), 2), "temp_c": round(51.5 + 2 * math.sin(t / 3600), 2), "rx_q": "ok",
            "fw": "SGCk10005096", "wan_ip": "203.0.113.25", "ipv6_prefix": "2001:db8:1234:5600::/56", "olt": "ALCL"}


def demo_plug() -> dict:
    return {"enabled": True, "ok": True, "error": None, "ts": time.time(), "url": "http://192.168.1.50", "kind": "Shelly (Gen2/3)",
            "watts": round(_w(171, 22, 30, 3), 1), "kwh": 812.4}


def demo_backups() -> dict:
    now = time.time()
    return {"appdata": {"first_ts": now - 40 * 86400, "count": 40, "last_ts": now - 6 * 3600, "last_ok_ts": now - 6 * 3600, "status": "ok", "msg": ""},
            "fotos-offsite": {"first_ts": now - 60 * 86400, "count": 9, "last_ts": now - 2 * 86400, "last_ok_ts": now - 2 * 86400, "status": "ok", "msg": "", "days": 7},
            "appdata-b2": {"first_ts": now - 20 * 86400, "count": 20, "last_ts": now - 9 * 3600, "last_ok_ts": now - 9 * 3600, "status": "ok", "msg": "",
                           "info": {"tool": "Duplicacy", "storage": "b2", "directory": "/mnt/user/appdata", "duration": 412.0, "files": 184233,
                                    "size": 61.4e9, "new_files": 312, "new_size": 1.8e9, "uploaded": 0.6e9}},
            "nextcloud-db": {"first_ts": now - 30 * 86400, "count": 25, "last_ts": now - 4.2 * 86400, "last_ok_ts": now - 4.2 * 86400, "status": "ok",
                             "msg": "", "overdue": True}}


def demo_updates() -> dict:
    st = {n: "current" for n, _, _ in CONTAINERS}
    st.update(plex="update", immich="update", **{"nas-pulse": "local"})
    return {"checked_ts": time.time() - 3600, "items": {n: {"image": img, "status": st[n], "error": None} for n, img, _ in CONTAINERS}}
