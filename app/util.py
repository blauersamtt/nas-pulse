# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 zerokool
"""Kleine Hilfsfunktionen zum robusten Lesen von /sys-, /proc- und Unraid-Dateien."""
from __future__ import annotations

import ipaddress
import os
import re
import time


def read(path: str, default: str | None = None) -> str | None:
    try:
        with open(path, "r", errors="replace") as f:
            return f.read().strip()
    except Exception:
        return default


def read_int(path: str, default: int | None = None) -> int | None:
    v = read(path)
    try:
        return int(v) if v is not None else default
    except ValueError:
        return default


def parse_ranges(s: str | None) -> list[int]:
    """'0-15,20' -> [0..15, 20]"""
    out: list[int] = []
    if not s:
        return out
    for part in s.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            out.extend(range(int(a), int(b) + 1))
        else:
            out.append(int(part))
    return out


_INI_SECTION = re.compile(r'^\[\"?([^\]\"]+)\"?\]\s*$')
_INI_KV = re.compile(r'^([A-Za-z0-9_.\-]+)\s*=\s*"?(.*?)"?\s*$')


def parse_ini(path: str) -> dict:
    """Parst Unraid-INI (var.ini, disks.ini, *.cfg). Ohne Abschnitte -> flaches Dict."""
    text = read(path)
    if text is None:
        return {}
    root: dict = {}
    cur = root
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith(";"):
            continue
        m = _INI_SECTION.match(line)
        if m:
            cur = root.setdefault(m.group(1), {})
            continue
        m = _INI_KV.match(line)
        if m:
            cur[m.group(1)] = m.group(2)
    return root


def to_float(v, default: float | None = None) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def is_private_ip(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip.split("%")[0])
        if a.version == 6 and a.ipv4_mapped:
            a = a.ipv4_mapped
        return a.is_private or a.is_loopback or a.is_link_local
    except ValueError:
        return True


def tail_lines(path: str, max_bytes: int = 2_000_000) -> list[str]:
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if size > max_bytes:
                f.seek(size - max_bytes)
            data = f.read()
        return data.decode("utf-8", "replace").splitlines()
    except Exception:
        return []


class Rate:
    """Berechnet Raten (pro Sekunde) aus monoton steigenden Zählern."""

    def __init__(self) -> None:
        self._prev: dict = {}

    def __call__(self, key, value: float, now: float | None = None) -> float:
        now = now or time.monotonic()
        prev = self._prev.get(key)
        self._prev[key] = (value, now)
        if not prev:
            return 0.0
        dv, dt = value - prev[0], now - prev[1]
        if dt <= 0 or dv < 0:
            return 0.0
        return dv / dt

    def prune(self, alive_keys: set) -> None:
        for k in list(self._prev):
            if k not in alive_keys:
                del self._prev[k]
