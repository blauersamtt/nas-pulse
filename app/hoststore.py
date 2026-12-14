# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 zerokool
"""Platten und Dateisysteme auf jedem Linux-Server – nicht nur Unraid.

Unraid liefert Array, Parität und SMART fertig unter /var/local/emhttp. Auf anderen Systemen (Debian, Ubuntu,
Proxmox, TrueNAS SCALE, OpenMediaVault, Synology …) liest NAS Pulse stattdessen:
  - Platten aus /sys/block (Modell, Grösse, HDD/SSD, Temperatur über hwmon, I/O-Fehler)
  - Dateisysteme aus den Einhängepunkten des Hosts (/ als /host/root gemountet, nur lesend)
  - SMART über smartctl, wenn die Platten an den Container durchgereicht sind (-n standby: weckt keine Platte)
Das Ergebnis hat dieselbe Form wie collect_unraid(), damit Oberfläche, Regeln und Prognose gleich bleiben."""
from __future__ import annotations

import glob
import os
import re
import shutil
import socket
import subprocess
import time

from .collectors import collect_unraid
from .config import S
from .util import read

SKIP_BLK = re.compile(r"^(loop|ram|zram|dm-|md|sr|nbd|fd|rbd|zd|mmcblk\d+boot|mmcblk\d+rpmb)")
REAL_FS = {"ext2", "ext3", "ext4", "xfs", "btrfs", "zfs", "f2fs", "jfs", "reiserfs", "bcachefs", "ntfs", "ntfs3",
           "exfat", "vfat", "fuseblk", "fuse.mergerfs", "nfs", "nfs4", "cifs", "smb3"}
SKIP_MP = re.compile(r"^/(proc|sys|dev|run|snap|var/lib/docker|var/lib/containers|var/lib/kubelet|boot/efi)(/|$)")
_os_name: str | None = None
_kind: str | None = None


def rootfs() -> str | None:
    """Wurzel des Hosts im Container, falls gemountet (-v /:/host/root:ro,rslave)."""
    r = S.rootfs
    return r if r and os.path.isdir(os.path.join(r, "etc")) else None


def host_kind() -> str:
    """'unraid' oder 'linux'. Unraid erkennt man an /var/local/emhttp, /boot/config oder /etc/unraid-version."""
    global _kind
    if _kind != "unraid":
        r = rootfs()
        unraid = (os.path.isfile(f"{S.emhttp}/var.ini") or os.path.isfile(f"{S.boot_config}/ident.cfg")
                  or bool(r and os.path.isfile(os.path.join(r, "etc/unraid-version"))))
        _kind = "unraid" if unraid else "linux"
    return _kind


def os_name() -> str | None:
    """«Debian GNU/Linux 12 (bookworm)» aus os-release des Hosts."""
    global _os_name
    if _os_name is None:
        _os_name = ""
        for base in filter(None, (rootfs(), "/proc/1/root")):
            txt = read(os.path.join(base, "etc/os-release"))
            if txt:
                m = re.search(r'^PRETTY_NAME="?([^"\n]+)"?', txt, re.M)
                if m:
                    _os_name = m.group(1).strip()
                    break
    return _os_name or None


# --------------------------------------------------------------------------- Platten
def _num(path: str) -> int | None:
    v = (read(path) or "").strip()
    try:
        return int(v, 16) if v.startswith("0x") else int(v)
    except ValueError:
        return None


def _disk_temp(blk: str) -> float | None:
    for pat in ("device/hwmon/hwmon*/temp1_input", "device/hwmon*/temp1_input", "device/device/hwmon/hwmon*/temp1_input"):
        for f in glob.glob(os.path.join(blk, pat)):
            v = _num(f)
            if v is not None and v > 0:
                return round(v / 1000, 1)
    return None


def list_disks() -> list[dict]:
    out = []
    base = os.path.join(S.sys, "block")
    for name in sorted(os.listdir(base)) if os.path.isdir(base) else []:
        if SKIP_BLK.match(name):
            continue
        blk = os.path.join(base, name)
        size = (_num(os.path.join(blk, "size")) or 0) * 512
        if size < 1e9:  # Kartenleser, leere Schächte
            continue
        rot = (read(os.path.join(blk, "queue/rotational")) or "0").strip() == "1"
        vendor = "" if name.startswith("nvme") else (read(os.path.join(blk, "device/vendor")) or "").strip()
        model = " ".join(filter(None, (vendor, (read(os.path.join(blk, "device/model")) or "").strip())))
        model = re.sub(r"^(ATA|Linux)\s+", "", model).strip()
        serial = (read(os.path.join(blk, "device/serial")) or "").strip()
        typ = "NVMe" if name.startswith("nvme") else "HDD" if rot else "SSD"
        out.append({"name": name, "device": name, "id": "_".join(filter(None, (model.replace(" ", "_"), serial))) or None,
                    "type": typ, "status": "DISK_OK", "color": None, "temp": _disk_temp(blk), "spun_down": False,
                    "errors": 0, "size": size, "free": None, "rotational": rot, "fs": None})
    return out


# --------------------------------------------------------------------------- Dateisysteme
def _unesc(s: str) -> str:
    return re.sub(r"\\(\d{3})", lambda m: chr(int(m.group(1), 8)), s)


def list_volumes() -> list[dict]:
    """Echte Dateisysteme des Hosts mit Belegung. Braucht / als /host/root (sonst Versuch über /proc/1/root)."""
    r = rootfs()
    if r:
        mi, prefix = read("/proc/self/mountinfo"), r.rstrip("/")
    else:
        mi, prefix = read("/proc/1/mountinfo"), None
    if not mi:
        return []
    seen, out = set(), []
    for ln in mi.splitlines():
        left, _, right = ln.partition(" - ")
        a, b = left.split(), right.split()
        if len(a) < 5 or len(b) < 2:
            continue
        devno, root, mp, fstype, src = a[2], _unesc(a[3]), _unesc(a[4]), b[0], _unesc(b[1])
        if prefix is not None:
            if mp != prefix and not mp.startswith(prefix + "/"):
                continue
            hmp, path = mp[len(prefix):] or "/", mp
        else:
            hmp, path = mp, "/proc/1/root" + mp
        if fstype not in REAL_FS or SKIP_MP.match(hmp) or (root not in ("/", "") and fstype != "btrfs"):
            continue
        net = fstype.startswith(("nfs", "cifs", "smb"))
        key = src.split("/")[0] if fstype == "zfs" else src if net else devno
        if key in seen:
            continue
        try:
            st = os.statvfs(path)
        except OSError:
            continue
        size = st.f_blocks * st.f_frsize
        if size < 2e9:  # /boot, EFI, kleine Hilfspartitionen
            continue
        seen.add(key)
        used = (st.f_blocks - st.f_bfree) * st.f_frsize
        out.append({"key": re.sub(r"[^\w.-]", "_", hmp.strip("/") or "root"), "name": hmp, "fs": fstype, "source": src,
                    "size": size, "used": used, "free": st.f_bavail * st.f_frsize, "network": net})
    out.sort(key=lambda v: (v["network"], v["name"] != "/", v["name"]))
    return out[:24]


# --------------------------------------------------------------------------- SMART (optional)
def smart_linux(devices: list[dict]) -> dict[str, dict] | None:
    """smartctl auf die durchgereichten Platten. None = nicht möglich (kein smartctl oder keine Geräte im Container)."""
    from .disks import parse_smart
    exe = shutil.which("smartctl")
    devs = [d for d in devices if os.path.exists(f"/dev/{d['device']}")]
    if not exe or not devs:
        return None
    out = {}
    for d in devs:
        try:
            p = subprocess.run([exe, "-n", "standby", "-H", "-A", f"/dev/{d['device']}"], capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if p.returncode & 2 and "STANDBY" in p.stdout.upper():
            continue  # schläft – nicht wecken, beim nächsten Mal wieder
        a = parse_smart(p.stdout)
        if a:
            out[d["name"]] = a
    return out


# --------------------------------------------------------------------------- Gesamt
def collect_storage() -> dict | None:
    """Unraid: wie bisher. Sonst: Platten und Dateisysteme aus Linux, in derselben Form."""
    if host_kind() == "unraid":
        u = collect_unraid()
        if u:
            u["kind"] = "unraid"
        return u
    return {
        "kind": "linux", "name": socket.gethostname(), "version": None, "os": os_name(),
        "array_state": None, "fs_state": None, "num_disabled": 0, "num_invalid": 0, "num_missing": 0,
        "parity": {"active": False, "paused": False, "action": "", "label": None, "pct": None, "speed_bps": None,
                   "eta_s": None, "errors": None, "last_check_ts": None, "last_errors": 0, "last_exit": None},
        "devices": list_disks(), "volumes": list_volumes(), "rootfs": bool(rootfs()), "ts": time.time(),
    }
