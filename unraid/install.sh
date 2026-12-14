#!/bin/bash
# NAS Pulse – Einrichtung auf Unraid ohne Klicken
# Copyright (C) 2026 zerokool – SPDX-License-Identifier: AGPL-3.0-or-later
#
# Im Unraid-Terminal (oben rechts >_):
#   bash <(wget -qO- https://raw.githubusercontent.com/blauersamtt/nas-pulse/main/unraid/install.sh)
#
# - Neu: legt den Container genau wie das Template an (mit Eintrag unter Docker → Edit und Updates wie gewohnt),
#   Lüftersteuerung frei (sys = Read/Write), Zeitzone von Unraid, zufälliges Passwort.
# - Schon installiert: schaltet auf Wunsch die Lüftersteuerung frei (Container wird neu erstellt, Daten bleiben).
# - Immer: zeigt Adresse, Passwort (falls erzeugt) und einen Verbindungscode für ein anderes NAS Pulse.
#
# Optionen:  --nur-lesen   Lüfter nur anzeigen, nicht steuern (sys = Read-only)
#            --port N      anderer Port als 8765 (nur bei Neuinstallation)
#            --ja          nicht nachfragen
set -euo pipefail

RAW="${NP_RAW:-https://raw.githubusercontent.com/blauersamtt/nas-pulse/main}"
TPL_DIR="${NP_TPL_DIR:-/boot/config/plugins/dockerMan/templates-user}"
IDENT="${NP_IDENT:-/boot/config/ident.cfg}"
DRY="${NP_DRY:-}"          # nur zum Testen: nichts ausführen, docker-Befehl anzeigen
NAME=NAS-Pulse
SYSMODE=rw
PORT=8765
YES=""

while [ $# -gt 0 ]; do
  case "$1" in
    --nur-lesen|--readonly) SYSMODE=ro ;;
    --port) PORT="${2:-}"; shift ;;
    --ja|--yes|-y) YES=1 ;;
    *) echo "Unbekannte Option: $1" >&2; exit 2 ;;
  esac
  shift
done
case "$PORT" in ''|*[!0-9]*) echo "Port muss eine Zahl sein" >&2; exit 2 ;; esac

say()  { printf '\n\033[1m%s\033[0m\n' "$*"; }
ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
die()  { printf '\n\033[31mFehler:\033[0m %s\n' "$*" >&2; exit 1; }
ask()  { [ -n "$YES" ] && return 0; local a; read -r -p "$1 [J/n] " a </dev/tty || true; case "$a" in ''|[JjYy]*) return 0 ;; *) return 1 ;; esac; }
run()  { if [ -n "$DRY" ]; then { printf '  [Test] '; printf '%q ' "$@"; echo; } >&2; else "$@"; fi; }
fetch(){ wget -qO "$2" "$1" 2>/dev/null || curl -fsSL -o "$2" "$1"; }
xmlval(){ sed 's/&amp;/\&/g; s/&lt;/</g; s/&gt;/>/g; s/&quot;/"/g; s/&apos;/'"'"'/g'; }

if [ -z "$DRY" ]; then
  [ -d /boot/config/plugins/dockerMan ] || die "Das ist kein Unraid-Server."
  command -v docker >/dev/null && docker info >/dev/null 2>&1 || die "Docker läuft nicht – unter Einstellungen → Docker einschalten."
fi

exists() { [ -z "$DRY" ] && docker inspect "$NAME" >/dev/null 2>&1; }
TPL="$TPL_DIR/my-$NAME.xml"

# ---------------------------------------------------------------- Container aus einem Template erstellen
create_from() {   # $1 = Template-Datei
  local src="$1" line typ tgt mode val repo extra webui icon
  local -a args=()
  while IFS= read -r line; do
    typ=$(printf '%s' "$line" | sed -n 's/.* Type="\([^"]*\)".*/\1/p')
    tgt=$(printf '%s' "$line" | sed -n 's/.* Target="\([^"]*\)".*/\1/p')
    mode=$(printf '%s' "$line" | sed -n 's/.* Mode="\([^"]*\)".*/\1/p')
    val=$(printf '%s' "$line" | sed -n 's/.*>\([^<]*\)<\/Config>.*/\1/p' | xmlval)
    case "$typ" in
      Variable) args+=(-e "$tgt=$val") ;;
      Path)     if [ -n "$val" ]; then args+=(-v "$val:$tgt:${mode:-rw}"); fi ;;
    esac
  done < <(grep '<Config ' "$src")
  repo=$(sed -n 's/.*<Repository>\(.*\)<\/Repository>.*/\1/p' "$src" | head -1)
  extra=$(sed -n 's/.*<ExtraParams>\(.*\)<\/ExtraParams>.*/\1/p' "$src" | head -1)
  webui=$(sed -n 's/.*<WebUI>\(.*\)<\/WebUI>.*/\1/p' "$src" | head -1)
  icon=$(sed -n 's/.*<Icon>\(.*\)<\/Icon>.*/\1/p' "$src" | head -1)
  [ -n "$repo" ] || die "Im Template fehlt das Image."
  # shellcheck disable=SC2206
  local -a ex=($extra)
  run docker pull "$repo" >/dev/null
  run docker run -d --name="$NAME" --net=host "${ex[@]}" \
    -l net.unraid.docker.managed=dockerman -l "net.unraid.docker.webui=$webui" -l "net.unraid.docker.icon=$icon" \
    "${args[@]}" "$repo" >/dev/null
}

datadir_of() {   # appdata-Pfad aus Template
  sed -n 's/.*Target="\/config".*>\([^<]*\)<\/Config>.*/\1/p' "$1" | head -1
}

# ---------------------------------------------------------------- Neu oder schon da?
if exists; then
  say "NAS Pulse ist auf diesem Server schon installiert."
  DATA=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/config"}}{{.Source}}{{end}}{{end}}' "$NAME")
  PORT=$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$NAME" | sed -n 's/^NP_PORT=//p' | head -1)
  PORT=${PORT:-8765}
  SYSRW=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/host/sys"}}{{.RW}}{{end}}{{end}}' "$NAME")
  if [ "$SYSMODE" = rw ] && [ "$SYSRW" != true ]; then
    if [ ! -f "$TPL" ]; then
      echo "  Lüftersteuerung ist aus. Den Container hat nicht Unraids Docker-Seite angelegt – bitte dort unter Edit → sys → Read/Write umstellen."
    elif ask "  Lüftersteuerung freischalten? Der Container wird dafür neu erstellt – Einstellungen und Verlauf bleiben."; then
      cp "$TPL" "$TPL.bak"
      sed -i '/Target="\/host\/sys"/ s/Mode="ro"/Mode="rw"/' "$TPL"
      run docker stop "$NAME" >/dev/null
      run docker rm "$NAME" >/dev/null
      create_from "$TPL"
      ok "Lüftersteuerung freigeschaltet (Sicherung des Templates: $TPL.bak)"
    fi
  else
    ok "Lüftersteuerung: $([ "$SYSRW" = true ] && echo frei || echo 'nur lesen')"
  fi
else
  say "1/3  Template holen"
  tmp=$(mktemp)
  trap 'rm -f "$tmp"' EXIT
  fetch "$RAW/unraid/nas-pulse.xml" "$tmp" || die "Template nicht ladbar – Internetverbindung prüfen."
  grep -q '<Container' "$tmp" || die "Das Template sieht falsch aus."
  TZV=$(sed -n 's/^timeZone="\(.*\)"/\1/p' "$IDENT" 2>/dev/null | head -1 || true)
  if [ -n "$TZV" ]; then sed -i '/Target="TZ"/ s#>[^<]*</Config>#>'"$TZV"'</Config>#' "$tmp"; fi
  sed -i '/Target="NP_PORT"/ s#>[^<]*</Config>#>'"$PORT"'</Config>#; s#\[PORT:[0-9]*\]#[PORT:'"$PORT"']#' "$tmp"
  sed -i '/Target="\/host\/sys"/ s/Mode="r[ow]"/Mode="'"$SYSMODE"'"/' "$tmp"
  mkdir -p "$TPL_DIR"
  if [ -f "$TPL" ]; then cp "$TPL" "$TPL.bak"; fi
  cp "$tmp" "$TPL"
  ok "Template gespeichert – später änderbar unter Docker → $NAME → Edit"
  DATA=$(datadir_of "$TPL")
  DATA=${NP_DATA_OVERRIDE:-${DATA:-/mnt/user/appdata/nas-pulse}}

  say "2/3  Container anlegen (Image wird geladen, dauert beim ersten Mal etwas)"
  mkdir -p "$DATA"
  create_from "$TPL"
  ok "Container läuft – Zeitzone ${TZV:-Standard}, Lüftersteuerung $([ "$SYSMODE" = rw ] && echo frei || echo 'nur lesen')"
fi

# ---------------------------------------------------------------- Zugangsschlüssel für andere NAS Pulse
DATA=${NP_DATA_OVERRIDE:-$DATA}
mkdir -p "$DATA"
KF="$DATA/link_key"
if [ ! -s "$KF" ]; then
  ( umask 077; printf 'npk_%s' "$(head -c 30 /dev/urandom | base64 | tr '+/' '-_' | tr -d '=\n')" > "$KF" )
fi
KEY=$(tr -d '\r\n' < "$KF")

# ---------------------------------------------------------------- Warten, bis es antwortet
if [ -z "$DRY" ]; then
  for _ in $(seq 1 90); do curl -fs -m 2 "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1 && break; sleep 1; done
  curl -fs -m 2 "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1 || echo "  (NAS Pulse startet noch – Log unter Docker → $NAME → Logs)"
fi

# ---------------------------------------------------------------- Ausgabe
LAN=$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -1 || true)
TS=$(tailscale ip -4 2>/dev/null | head -1 || true)
HOST=$(hostname 2>/dev/null || echo Server)
URL="http://${TS:-${LAN:-127.0.0.1}}:$PORT"
JSON=$(printf '{"u":"%s","k":"%s","n":"%s"}' "$URL" "$KEY" "$HOST")
CODE="npkc_$(printf '%s' "$JSON" | base64 | tr -d '\n=' | tr '+/' '-_')"

say "3/3  Fertig"
if [ -n "$LAN" ]; then echo "  Im Heimnetz:    http://$LAN:$PORT"; fi
if [ -n "$TS" ]; then echo "  Über Tailscale: http://$TS:$PORT"; fi
if [ -s "$DATA/initial_password.txt" ]; then
  echo "  Passwort:       $(tr -d '\r\n' < "$DATA/initial_password.txt")   (in NAS Pulse unter Einstellungen → Anmeldung änderbar)"
fi
if [ -z "$TS" ]; then echo "  Hinweis: Tailscale läuft hier nicht (Plugin „Tailscale“ aus den Apps). Der Code enthält deshalb die Heimnetz-Adresse."; fi
echo
echo "  Verbindungscode – im Haupt-Server unter Einstellungen → Server einfügen:"
echo
printf '  \033[1m%s\033[0m\n' "$CODE"
echo
echo "  Der Code gibt vollen Zugriff auf dieses NAS Pulse – wie ein Passwort behandeln."
