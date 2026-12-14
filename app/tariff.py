# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 zerokool
"""Strompreis automatisch aus den offenen Tarifdaten der ElCom (Schweiz).

Quelle: Eidgenössische Elektrizitätskommission, "Strompreis per Stromnetzbetreiber",
als Linked Open Data auf LINDAS (lindas.admin.ch). Die Tarife gelten pro Gemeinde,
Netzbetreiber und Verbrauchsprofil (H1–H8) für ein Kalenderjahr und sind ohne MWST.

Die Gemeinde wird in der Oberfläche gewählt (gespeichert in /config/tariff.json) oder
über NP_GEMEINDE vorgegeben (Name, PLZ oder BFS-Nummer). Ohne Gemeinde gilt NP_PRICE_KWH.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import unicodedata
from datetime import datetime

import httpx

from .config import S
from .i18n import L, Txt, tr

log = logging.getLogger("naspulse")

CUBE = "https://energy.ld.admin.ch/elcom/electricityprice"
# Die Oberfläche zeigt im Auswahlfeld nur den Teil vor dem „–“: der Gedankenstrich muss in beiden Sprachen bleiben.
CATEGORIES = {
    "H1": Txt("1 600 kWh/Jahr – 2-Zimmer-Wohnung, Elektroherd",
              "1,600 kWh/year – 2-room apartment, electric stove"),
    "H2": Txt("2 500 kWh/Jahr – 4-Zimmer-Wohnung, Elektroherd",
              "2,500 kWh/year – 4-room apartment, electric stove"),
    "H3": Txt("4 500 kWh/Jahr – 4-Zimmer-Wohnung, Elektroherd und Elektroboiler",
              "4,500 kWh/year – 4-room apartment, electric stove and electric water heater"),
    "H4": Txt("4 500 kWh/Jahr – 5-Zimmer-Wohnung, Elektroherd und Tumbler (Referenz der ElCom)",
              "4,500 kWh/year – 5-room apartment, electric stove and tumble dryer (ElCom reference)"),
    "H5": Txt("7 500 kWh/Jahr – 5-Zimmer-Einfamilienhaus, Elektroherd, Boiler, Tumbler",
              "7,500 kWh/year – 5-room single-family house, electric stove, water heater, tumble dryer"),
    "H6": Txt("25 000 kWh/Jahr – Einfamilienhaus mit elektrischer Widerstandsheizung",
              "25,000 kWh/year – single-family house with electric resistance heating"),
    "H7": Txt("13 000 kWh/Jahr – Einfamilienhaus mit Wärmepumpe",
              "13,000 kWh/year – single-family house with heat pump"),
    "H8": Txt("7 500 kWh/Jahr – grosse, hoch elektrifizierte Eigentumswohnung",
              "7,500 kWh/year – large, highly electrified condominium"),
}
_Q_MUNIS = """PREFIX schema: <http://schema.org/>
SELECT ?id ?name ?canton (GROUP_CONCAT(DISTINCT ?postalCode; separator=" ") AS ?postalCodes) WHERE {
  ?m a <https://schema.ld.admin.ch/Municipality> ; schema:identifier ?id ; schema:name ?name ; schema:containedInPlace ?c .
  ?c a <https://schema.ld.admin.ch/Canton> ; schema:alternateName ?canton .
  OPTIONAL { ?m schema:postalCode ?postalCode }
} GROUP BY ?id ?name ?canton"""


def _q_tariff(muni: int, category: str, year: int) -> str:
    # Nur geprüfte Ganzzahlen und Kategorie-Codes landen in der Abfrage.
    if not (0 < muni < 100000) or not re.fullmatch(r"[HC]\d", category) or not (2000 < year < 2100):
        raise ValueError(L("ungültige Parameter", "invalid parameters"))
    return f"""PREFIX cube: <https://cube.link/>
PREFIX d: <{CUBE}/dimension/>
PREFIX schema: <http://schema.org/>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
SELECT ?period ?operator ?operatorName ?total ?energy ?gridusage ?charge ?aidfee WHERE {{
  <{CUBE}> cube:observationSet/cube:observation ?o .
  ?o d:municipality <https://ld.admin.ch/municipality/{muni}> ;
     d:category <{CUBE}/category/{category}> ;
     d:product <{CUBE}/product/standard> ;
     d:period ?period ; d:operator ?operator ; d:total ?total .
  OPTIONAL {{ ?o d:energy ?energy }} OPTIONAL {{ ?o d:gridusage ?gridusage }}
  OPTIONAL {{ ?o d:charge ?charge }} OPTIONAL {{ ?o d:aidfee ?aidfee }}
  OPTIONAL {{ ?operator schema:name ?operatorName }}
  FILTER(?period >= "{year}"^^xsd:gYear)
}}"""


def _norm(s: str) -> str:
    s = s.lower().replace("ä", "a").replace("ö", "o").replace("ü", "u")
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    s = re.sub(r"\bsankt\b|\bst\.", "st", s)  # "Sankt Gallen" findet "St. Gallen"
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


class Tariff:
    def __init__(self) -> None:
        self.cfg_file = S.data_dir / "tariff.json"
        self.muni_file = S.data_dir / "gemeinden.json"
        self.cfg: dict = self._read(self.cfg_file) or {}
        self.munis: list[list] = (self._read(self.muni_file) or {}).get("items", [])
        self.error: str | None = None
        self.wake = asyncio.Event()

    # ------------------------------------------------------------ Hilfen
    @staticmethod
    def _read(path) -> dict | None:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _save(self) -> None:
        self.cfg_file.write_text(json.dumps(self.cfg, ensure_ascii=False, indent=1), encoding="utf-8")

    @staticmethod
    async def _sparql(query: str, timeout: float = 30) -> list[dict]:
        last = None
        for url in (S.lindas_url, "https://cached.lindas.admin.ch/query"):
            try:
                async with httpx.AsyncClient(timeout=timeout) as c:
                    r = await c.post(url, data={"query": query}, headers={"Accept": "application/sparql-results+json"})
                    r.raise_for_status()
                    return [{k: v["value"] for k, v in b.items()} for b in r.json()["results"]["bindings"]]
            except (httpx.HTTPError, ValueError, KeyError) as e:
                last = e
        raise RuntimeError(L(f"ElCom-Daten nicht erreichbar ({last})", f"ElCom data unreachable ({last})"))

    # ------------------------------------------------------------ Gemeinden
    async def _load_munis(self) -> None:
        data = self._read(self.muni_file) or {}
        if self.munis and time.time() - data.get("ts", 0) < 30 * 86400:
            return
        rows = await self._sparql(_Q_MUNIS, timeout=60)
        # Nur aktuelle Gemeinden (aufgelöste haben keine Postleitzahl mehr)
        self.munis = sorted([[int(r["id"]), r["name"], r["canton"], r.get("postalCodes", "")] for r in rows
                             if r.get("postalCodes") and r["id"].isdigit()], key=lambda m: m[1])
        self.muni_file.write_text(json.dumps({"ts": time.time(), "items": self.munis}, ensure_ascii=False), encoding="utf-8")

    async def search(self, q: str) -> list[dict]:
        q = (q or "").strip()
        if len(q) < 2:
            return []
        await self._load_munis()
        out = []
        if q.isdigit():
            for m in self.munis:
                plz = m[3].split()
                if q in plz:
                    out.append((0, m))
                elif len(q) < 4 and any(p.startswith(q) for p in plz):
                    out.append((1, m))
                elif str(m[0]) == q:  # BFS-Nummer
                    out.append((2, m))
        else:
            nq = _norm(q)
            for m in self.munis:
                n = _norm(m[1])
                if n == nq:
                    out.append((0, m))
                elif n.startswith(nq):
                    out.append((1, m))
                elif nq in n:
                    out.append((2, m))
        out.sort(key=lambda x: (x[0], x[1][1]))
        return [{"id": m[0], "name": m[1], "canton": m[2], "plz": m[3].split()[:3]} for _, m in out[:12]]

    async def _resolve_env(self) -> None:
        """NP_GEMEINDE (Name, PLZ oder BFS-Nr.) übernehmen, solange in der Oberfläche nichts gewählt wurde."""
        want = S.gemeinde
        if not want or self.cfg.get("source") == "ui" or self.cfg.get("env") == want:
            return
        hits = await self.search(want)
        if not hits:
            self.error = L(f"Gemeinde „{want}“ (NP_GEMEINDE) nicht gefunden", f"Municipality “{want}” (NP_GEMEINDE) not found")
            return
        h = hits[0]
        self.cfg = {"source": "env", "env": want, "municipality": {k: h[k] for k in ("id", "name", "canton")},
                    "category": S.tariff_category if S.tariff_category in CATEGORIES else "H4",
                    "operator": None, "rows": [], "fetched": 0}
        self._save()

    # ------------------------------------------------------------ Tarif
    async def fetch(self) -> None:
        m = self.cfg.get("municipality")
        if not m:
            return
        year = datetime.now().year
        rows = await self._sparql(_q_tariff(int(m["id"]), self.cfg.get("category", "H4"), year))
        self.cfg["rows"] = sorted(({"year": int(r["period"]), "operator": r["operator"], "operator_name": r.get("operatorName", "?"),
                                    **{k: float(r[k]) for k in ("total", "energy", "gridusage", "charge", "aidfee") if r.get(k)}}
                                   for r in rows), key=lambda r: (r["year"], r["operator_name"]))
        self.cfg["fetched"] = time.time()
        self.error = None if self.cfg["rows"] else L(f"Keine ElCom-Tarife für {m['name']} ab {year} gefunden",
                                                     f"No ElCom tariffs found for {m['name']} from {year} on")
        self._save()

    async def set(self, muni_id: int | None, category: str = "H4", operator: str | None = None) -> dict:
        if not muni_id:
            self.cfg = {"source": "ui", "municipality": None}
            self.error = None
            self._save()
            return self.state()
        if category not in CATEGORIES:
            raise ValueError(L("Unbekannte Kategorie", "Unknown category"))
        m = self.cfg.get("municipality")
        if m and int(m["id"]) == int(muni_id) and self.cfg.get("category") == category and self.cfg.get("rows"):
            self.cfg.update(source="ui", operator=operator)  # nur Netzbetreiber gewechselt
            self._save()
            return self.state()
        await self._load_munis()
        hit = next((x for x in self.munis if x[0] == int(muni_id)), None)
        if not hit:
            raise ValueError(L("Gemeinde nicht gefunden", "Municipality not found"))
        self.cfg = {"source": "ui", "municipality": {"id": hit[0], "name": hit[1], "canton": hit[2]},
                    "category": category, "operator": operator, "rows": [], "fetched": 0}
        await self.fetch()
        return self.state()

    async def loop(self) -> None:
        while True:
            try:
                await self._resolve_env()
                rows, year = self.cfg.get("rows") or [], datetime.now().year
                stale = time.time() - self.cfg.get("fetched", 0) > 7 * 86400 or not any(r["year"] == year for r in rows)
                if self.cfg.get("municipality") and stale:
                    await self.fetch()
                    st = self.state()
                    if st["active"]:
                        log.info(L("Strompreis %s: %.2f Rp./kWh inkl. MWST", "Power price %s: %.2f Rp./kWh incl. VAT"),
                                 st["municipality"]["name"], st["rp_incl"])
            except Exception as e:  # Netz weg o. ä.: alten Wert behalten, in einer Stunde erneut
                self.error = str(e)
                log.warning(L("Strompreis: %s", "Power price: %s"), e)
            self.wake.clear()
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=3600)
            except asyncio.TimeoutError:
                pass

    # ------------------------------------------------------------ Ausgabe
    def _pick(self, year: int) -> dict | None:
        rows = [r for r in self.cfg.get("rows") or [] if r["year"] == year]
        if not rows:
            return None
        op = self.cfg.get("operator")
        return next((r for r in rows if r["operator"] == op), rows[0])

    def price(self) -> float:
        cur = self._pick(datetime.now().year)
        if cur:
            return round(cur["total"] * (1 + S.vat / 100) / 100, 4)
        return S.price_kwh

    @property
    def currency(self) -> str:
        if S.currency:
            return S.currency
        return "CHF" if self.cfg.get("municipality") else "€"

    def state(self) -> dict:
        year = datetime.now().year
        cur, nxt = self._pick(year), self._pick(year + 1)
        ops: dict[str, str] = {}
        for r in self.cfg.get("rows") or []:
            ops.setdefault(r["operator"], r["operator_name"])

        def incl(r):
            return round(r["total"] * (1 + S.vat / 100), 2) if r else None

        return {
            "active": cur is not None, "price_kwh": self.price(), "currency": self.currency, "manual_price": S.price_kwh,
            "municipality": self.cfg.get("municipality"), "category": self.cfg.get("category", "H4"),
            "categories": tr(CATEGORIES), "source": self.cfg.get("source"), "fetched": self.cfg.get("fetched"),
            "vat": S.vat, "year": year, "current": cur, "next": nxt, "rp_incl": incl(cur), "next_rp_incl": incl(nxt),
            "operators": [{"id": k, "name": v} for k, v in ops.items()], "operator": (cur or {}).get("operator"),
            "error": self.error, "env": S.gemeinde or None,
        }
