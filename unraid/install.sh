#!/bin/bash
# NAS Pulse – one-command setup for Unraid and other Linux servers with Docker
# NAS Pulse – Einrichtung mit einem Befehl, auf Unraid und anderen Linux-Servern mit Docker
# Copyright (C) 2026 zerokool – SPDX-License-Identifier: AGPL-3.0-or-later
#
# Unraid: in the terminal (top right >_).  Other Linux servers: as root or with sudo.
# Unraid: im Terminal (oben rechts >_).  Andere Linux-Server: als root bzw. mit sudo.
#   bash <(wget -qO- https://raw.githubusercontent.com/blauersamtt/nas-pulse/main/unraid/install.sh)
#
# - Unraid neu: legt den Container genau wie das Template an (mit Eintrag unter Docker → Edit und Updates wie gewohnt),
#   Lüftersteuerung frei (sys = Read/Write), Zeitzone von Unraid, zufälliges Passwort.
# - Linux neu: Container "nas-pulse" mit Daten unter /opt/nas-pulse, Zeitzone des Servers, Lüftersteuerung frei.
# - Schon installiert: schaltet auf Wunsch die Lüftersteuerung frei (Container wird neu erstellt, Daten bleiben).
# - Immer: zeigt Adresse, Passwort (falls erzeugt) und einen Verbindungscode für ein anderes NAS Pulse.
#
# Options / Optionen: see --help / siehe --help
#   --read-only, --nur-lesen   don't control fans / Lüfter nur anzeigen, nicht steuern (sys = Read-only)
#   --port N                   port other than 8765 / anderer Port als 8765 (nur bei Neuinstallation)
#   --smart                    (Linux only / nur Linux) SMART values, container runs privileged / SMART-Werte, Container läuft privilegiert
#   --yes, --ja, -y            don't ask / nicht nachfragen
# Language / Sprache: NP_LANG=de|en, otherwise from the locale or the server's time zone.
set -euo pipefail

RAW="${NP_RAW:-https://raw.githubusercontent.com/blauersamtt/nas-pulse/main}"
TPL_DIR="${NP_TPL_DIR:-/boot/config/plugins/dockerMan/templates-user}"
IDENT="${NP_IDENT:-/boot/config/ident.cfg}"
DRY="${NP_DRY:-}"          # nur zum Testen: nichts ausführen, docker-Befehl anzeigen
IMAGE="${NP_IMAGE:-ghcr.io/blauersamtt/nas-pulse:latest}"
SYSMODE=rw
PORT=8765
YES=""
SMART=""

# ---------------------------------------------------------------- Sprache / language
host_tz() {
  { timedatectl show -p Timezone --value 2>/dev/null || cat /etc/timezone 2>/dev/null \
    || readlink /etc/localtime 2>/dev/null | sed 's#.*/zoneinfo/##'; } | head -1
}
ui_lang() {   # NP_LANG, sonst Locale (de*), sonst Zeitzone des Servers (DACH), sonst Englisch
  local loc tz
  case "${NP_LANG:-}" in de|de[_-]*|DE*) echo de; return 0 ;; en|en[_-]*|EN*) echo en; return 0 ;; esac
  loc="${LC_ALL:-${LC_MESSAGES:-${LANG:-}}}"
  case "$loc" in de*) echo de; return 0 ;; esac
  tz=$(host_tz 2>/dev/null || true)
  if [ -z "$tz" ] && [ -r "$IDENT" ]; then
    tz=$(sed -n 's/^timeZone="\(.*\)"/\1/p' "$IDENT" 2>/dev/null | head -1 || true)
  fi
  case "$tz" in
    Europe/Zurich|Europe/Berlin|Europe/Vienna|Europe/Busingen|Europe/Vaduz|Europe/Luxembourg) echo de ;;
    *) echo en ;;
  esac
}
NP_UI=$(ui_lang)
t() { if [ "$NP_UI" = de ]; then printf '%s' "$1"; else printf '%s' "$2"; fi; }

usage() {
  if [ "$NP_UI" = de ]; then
    cat <<'EOF'
NAS Pulse – Einrichtung mit einem Befehl (Unraid und andere Linux-Server mit Docker)

  Unraid:  bash <(wget -qO- https://raw.githubusercontent.com/blauersamtt/nas-pulse/main/unraid/install.sh) [Optionen]
  Linux:   sudo bash -c "$(wget -qO- https://raw.githubusercontent.com/blauersamtt/nas-pulse/main/unraid/install.sh)" -- [Optionen]

Optionen:
  --nur-lesen, --read-only   Lüfter nur anzeigen, nicht steuern (sys = nur lesend)
  --port N                   anderer Port als 8765 (nur bei Neuinstallation)
  --smart                    (nur Linux) Zugriff auf die Platten für SMART-Werte (Container läuft privilegiert)
  --ja, --yes, -y            nicht nachfragen
  -h, --hilfe, --help        diese Hilfe anzeigen

Sprache: NP_LANG=de oder NP_LANG=en vor den Befehl setzen, z. B. NP_LANG=en bash <(wget …).
Ohne NP_LANG gilt die Spracheinstellung bzw. die Zeitzone des Servers.
EOF
  else
    cat <<'EOF'
NAS Pulse – one-command setup (Unraid and other Linux servers with Docker)

  Unraid:  bash <(wget -qO- https://raw.githubusercontent.com/blauersamtt/nas-pulse/main/unraid/install.sh) [options]
  Linux:   sudo bash -c "$(wget -qO- https://raw.githubusercontent.com/blauersamtt/nas-pulse/main/unraid/install.sh)" -- [options]

Options:
  --read-only, --nur-lesen   only show fans, don't control them (sys = read-only)
  --port N                   use a port other than 8765 (new installs only)
  --smart                    (Linux only) disk access for SMART values (container runs privileged)
  --yes, --ja, -y            don't ask
  -h, --help, --hilfe        show this help

Language: put NP_LANG=en or NP_LANG=de in front of the command, e.g. NP_LANG=de bash <(wget …).
Without NP_LANG, the server's language setting or time zone decides.
EOF
  fi
}

while [ $# -gt 0 ]; do
  case "$1" in
    --nur-lesen|--read-only|--readonly) SYSMODE=ro ;;
    --port) PORT="${2:-}"; shift ;;
    --smart) SMART=1 ;;
    --ja|--yes|-y) YES=1 ;;
    -h|--help|--hilfe) usage; exit 0 ;;
    *) echo "$(t 'Unbekannte Option' 'Unknown option'): $1  ($(t 'Hilfe: --help' 'help: --help'))" >&2; exit 2 ;;
  esac
  shift
done
case "$PORT" in ''|*[!0-9]*) echo "$(t 'Port muss eine Zahl sein' 'Port must be a number')" >&2; exit 2 ;; esac

say()  { printf '\n\033[1m%s\033[0m\n' "$*"; }
ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
die()  { printf '\n\033[31m%s:\033[0m %s\n' "$(t Fehler Error)" "$*" >&2; exit 1; }
ask()  { [ -n "$YES" ] && return 0; local a; read -r -p "$1 $(t '[J/n]' '[Y/n]') " a </dev/tty || true; case "$a" in ''|[JjYy]*) return 0 ;; *) return 1 ;; esac; }
run()  { if [ -n "$DRY" ]; then { printf '  %s ' "$(t '[Test]' '[dry run]')"; printf '%q ' "$@"; echo; } >&2; else "$@"; fi; }
fetch(){ wget -qO "$2" "$1" 2>/dev/null || curl -fsSL -o "$2" "$1"; }
xmlval(){ sed 's/&amp;/\&/g; s/&lt;/</g; s/&gt;/>/g; s/&quot;/"/g; s/&apos;/'"'"'/g'; }
fans() { if [ "$1" = on ]; then t frei enabled; else t 'nur lesen' 'read-only'; fi; }   # Lüftersteuerung frei / nur lesen

# Unraid oder anderes Linux?
if [ -n "${NP_PLATFORM:-}" ]; then PLATFORM=$NP_PLATFORM
elif [ -d /boot/config/plugins/dockerMan ]; then PLATFORM=unraid
else PLATFORM=linux; fi
if [ "$PLATFORM" = unraid ]; then NAME=NAS-Pulse; else NAME=nas-pulse; fi

if [ -z "$DRY" ]; then
  if [ "$PLATFORM" = unraid ]; then
    command -v docker >/dev/null && docker info >/dev/null 2>&1 || die "$(t 'Docker läuft nicht – unter Einstellungen → Docker einschalten.' 'Docker is not running – turn it on under Settings → Docker.')"
  else
    [ "$(uname -s)" = Linux ] || die "$(t 'NAS Pulse braucht einen Linux-Server.' 'NAS Pulse needs a Linux server.')"
    command -v docker >/dev/null || die "$(t 'Docker fehlt – Anleitung: https://docs.docker.com/engine/install/' 'Docker is missing – install guide: https://docs.docker.com/engine/install/')"
    docker info >/dev/null 2>&1 || die "$(t 'Kein Zugriff auf Docker – mit sudo ausführen (oder läuft der Docker-Dienst nicht?).' 'No access to Docker – run it with sudo (or is the Docker service not running?).')"
  fi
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
  [ -n "$repo" ] || die "$(t 'Im Template fehlt das Image.' 'The template has no image.')"
  # shellcheck disable=SC2206
  local -a ex=($extra)
  run docker pull "$repo" >/dev/null
  run docker run -d --name="$NAME" --net=host "${ex[@]}" \
    -l net.unraid.docker.managed=dockerman -l "net.unraid.docker.webui=$webui" -l "net.unraid.docker.icon=$icon" \
    "${args[@]}" "$repo" >/dev/null
}

# ---------------------------------------------------------------- Linux: Container direkt anlegen
linux_run() {
  local -a ex=()
  if [ -n "$SMART" ]; then ex+=(--privileged); fi
  if [ -n "$TZV" ]; then ex+=(-e "TZ=$TZV"); fi
  run docker pull "$IMAGE" >/dev/null
  run docker run -d --name "$NAME" --restart unless-stopped --net=host --pid=host --cap-add SYS_PTRACE \
    -l ch.zerokool.nas-pulse.installer=1 "${ex[@]}" -e "NP_PORT=$PORT" \
    -v "$DATA:/config" -v /var/run/docker.sock:/var/run/docker.sock -v "/sys:/host/sys:$SYSMODE" \
    -v /:/host/root:ro,rslave -v /var/log:/host/log:ro "$IMAGE" >/dev/null
}

datadir_of() {   # appdata-Pfad aus Template
  sed -n 's/.*Target="\/config".*>\([^<]*\)<\/Config>.*/\1/p' "$1" | head -1
}

# ---------------------------------------------------------------- Neu oder schon da?
if exists; then
  say "$(t 'NAS Pulse ist auf diesem Server schon installiert.' 'NAS Pulse is already installed on this server.')"
  DATA=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/config"}}{{.Source}}{{end}}{{end}}' "$NAME")
  PORT=$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$NAME" | sed -n 's/^NP_PORT=//p' | head -1)
  PORT=${PORT:-8765}
  SYSRW=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/host/sys"}}{{.RW}}{{end}}{{end}}' "$NAME")
  MINE=$(docker inspect -f '{{index .Config.Labels "ch.zerokool.nas-pulse.installer"}}' "$NAME" 2>/dev/null || true)
  if [ "$PLATFORM" = linux ] && [ "$MINE" != 1 ]; then
    # von Hand bzw. mit docker compose angelegt: nichts anfassen
    if [ "$SYSMODE" = rw ] && [ "$SYSRW" != true ]; then
      echo "  $(t 'Lüftersteuerung ist aus. In der docker-compose.yml bei /sys:/host/sys das :ro weglassen und docker compose up -d.' 'Fan control is off. In docker-compose.yml, remove the :ro from /sys:/host/sys and run docker compose up -d.')"
    fi
    echo "  Update: docker compose pull && docker compose up -d"
  elif [ "$PLATFORM" = linux ]; then
    RE=""
    PRIV=$(docker inspect -f '{{.HostConfig.Privileged}}' "$NAME")
    if [ "$SYSRW" != true ]; then
      if [ "$SYSMODE" = rw ] && ask "  $(t 'Lüftersteuerung freischalten? Der Container wird dafür neu erstellt – Einstellungen und Verlauf bleiben.' 'Enable fan control? The container will be recreated for this – settings and history are kept.')"; then RE=1; else SYSMODE=ro; fi
    fi
    if [ -n "$SMART" ] && [ "$PRIV" != true ]; then RE=1; fi
    if [ "$PRIV" = true ]; then SMART=1; fi
    say "$(t 'Nach einer neuen Version schauen' 'Checking for a new version')"
    run docker pull "$IMAGE" >/dev/null
    if [ "$(docker inspect -f '{{.Image}}' "$NAME")" != "$(docker image inspect -f '{{.Id}}' "$IMAGE")" ]; then
      if ask "  $(t 'Neue Version geladen – Container jetzt damit neu erstellen? Einstellungen und Verlauf bleiben.' 'New version downloaded – recreate the container with it now? Settings and history are kept.')"; then RE=1; fi
    else
      ok "$(t 'Schon die neueste Version' 'Already the latest version')"
    fi
    if [ -n "$RE" ]; then
      TZV=$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$NAME" | sed -n 's/^TZ=//p' | head -1)
      run docker stop "$NAME" >/dev/null
      run docker rm "$NAME" >/dev/null
      linux_run
      ok "$(t 'Container neu erstellt – Lüftersteuerung' 'Container recreated – fan control') $(fans "$([ "$SYSMODE" = rw ] && echo on || echo off)"), SMART $([ -n "$SMART" ] && t an on || t aus off)"
    fi
  elif [ "$SYSMODE" = rw ] && [ "$SYSRW" != true ]; then
    if [ ! -f "$TPL" ]; then
      echo "  $(t 'Lüftersteuerung ist aus. Den Container hat nicht Unraids Docker-Seite angelegt – bitte dort unter Edit → sys → Read/Write umstellen.' "Fan control is off. This container wasn't created by Unraid's Docker page – please switch it there under Edit → sys → Read/Write.")"
    elif ask "  $(t 'Lüftersteuerung freischalten? Der Container wird dafür neu erstellt – Einstellungen und Verlauf bleiben.' 'Enable fan control? The container will be recreated for this – settings and history are kept.')"; then
      cp "$TPL" "$TPL.bak"
      sed -i '/Target="\/host\/sys"/ s/Mode="ro"/Mode="rw"/' "$TPL"
      run docker stop "$NAME" >/dev/null
      run docker rm "$NAME" >/dev/null
      create_from "$TPL"
      ok "$(t "Lüftersteuerung freigeschaltet (Sicherung des Templates: $TPL.bak)" "Fan control enabled (template backup: $TPL.bak)")"
    fi
  else
    ok "$(t 'Lüftersteuerung:' 'Fan control:') $(fans "$([ "$SYSRW" = true ] && echo on || echo off)")"
  fi
elif [ "$PLATFORM" = linux ]; then
  say "$(t '1/3  Vorbereiten' '1/3  Preparing')"
  DATA=${NP_DATA_OVERRIDE:-${DATA:-/opt/nas-pulse}}
  TZV=$(host_tz || true)
  mkdir -p "$DATA"
  ok "$(t "Daten unter $DATA, Zeitzone ${TZV:-Standard}" "Data in $DATA, time zone ${TZV:-default}")"
  say "$(t '2/3  Container anlegen (Image wird geladen, dauert beim ersten Mal etwas)' '2/3  Creating the container (downloading the image, takes a moment the first time)')"
  linux_run
  ok "$(t 'Container läuft – Lüftersteuerung' 'Container is running – fan control') $(fans "$([ "$SYSMODE" = rw ] && echo on || echo off)"), SMART $([ -n "$SMART" ] && t an on || t 'aus (mit --smart einschalten)' 'off (turn on with --smart)')"
  echo "  $(t 'Update später: denselben Befehl nochmals ausführen – er lädt die neue Version und erstellt den Container neu.' 'To update later: run the same command again – it downloads the new version and recreates the container.')"
else
  say "$(t '1/3  Template holen' '1/3  Getting the template')"
  tmp=$(mktemp)
  trap 'rm -f "$tmp"' EXIT
  fetch "$RAW/unraid/nas-pulse.xml" "$tmp" || die "$(t 'Template nicht ladbar – Internetverbindung prüfen.' 'Could not download the template – check the internet connection.')"
  grep -q '<Container' "$tmp" || die "$(t 'Das Template sieht falsch aus.' 'The template looks wrong.')"
  TZV=$(sed -n 's/^timeZone="\(.*\)"/\1/p' "$IDENT" 2>/dev/null | head -1 || true)
  if [ -n "$TZV" ]; then sed -i '/Target="TZ"/ s#>[^<]*</Config>#>'"$TZV"'</Config>#' "$tmp"; fi
  sed -i '/Target="NP_PORT"/ s#>[^<]*</Config>#>'"$PORT"'</Config>#; s#\[PORT:[0-9]*\]#[PORT:'"$PORT"']#' "$tmp"
  sed -i '/Target="\/host\/sys"/ s/Mode="r[ow]"/Mode="'"$SYSMODE"'"/' "$tmp"
  mkdir -p "$TPL_DIR"
  if [ -f "$TPL" ]; then cp "$TPL" "$TPL.bak"; fi
  cp "$tmp" "$TPL"
  ok "$(t "Template gespeichert – später änderbar unter Docker → $NAME → Edit" "Template saved – you can change it later under Docker → $NAME → Edit")"
  DATA=$(datadir_of "$TPL")
  DATA=${NP_DATA_OVERRIDE:-${DATA:-/mnt/user/appdata/nas-pulse}}

  say "$(t '2/3  Container anlegen (Image wird geladen, dauert beim ersten Mal etwas)' '2/3  Creating the container (downloading the image, takes a moment the first time)')"
  mkdir -p "$DATA"
  create_from "$TPL"
  ok "$(t "Container läuft – Zeitzone ${TZV:-Standard}, Lüftersteuerung" "Container is running – time zone ${TZV:-default}, fan control") $(fans "$([ "$SYSMODE" = rw ] && echo on || echo off)")"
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
  if [ "$PLATFORM" = unraid ]; then LOGS="Docker → $NAME → Logs"; else LOGS="docker logs $NAME"; fi
  curl -fs -m 2 "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1 || echo "  ($(t 'NAS Pulse startet noch – Log' 'NAS Pulse is still starting – log'): $LOGS)"
fi

# ---------------------------------------------------------------- Ausgabe
LAN=$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -1 || true)
TS=$(tailscale ip -4 2>/dev/null | head -1 || true)
HOST=$(hostname 2>/dev/null || echo Server)
URL="http://${TS:-${LAN:-127.0.0.1}}:$PORT"
JSON=$(printf '{"u":"%s","k":"%s","n":"%s"}' "$URL" "$KEY" "$HOST")
CODE="npkc_$(printf '%s' "$JSON" | base64 | tr -d '\n=' | tr '+/' '-_')"

say "$(t '3/3  Fertig' '3/3  Done')"
if [ -n "$LAN" ]; then echo "  $(t 'Im Heimnetz:   ' 'Home network:  ') http://$LAN:$PORT"; fi
if [ -n "$TS" ]; then echo "  $(t 'Über Tailscale:' 'Via Tailscale: ') http://$TS:$PORT"; fi
if [ -s "$DATA/initial_password.txt" ]; then
  echo "  $(t 'Passwort:      ' 'Password:      ') $(tr -d '\r\n' < "$DATA/initial_password.txt")   ($(t 'in NAS Pulse unter Einstellungen → Anmeldung änderbar' 'change it in NAS Pulse under Settings → Sign-in'))"
fi
if [ -z "$TS" ]; then
  if [ "$PLATFORM" = unraid ]; then W="$(t 'Plugin „Tailscale“ aus den Apps' 'the “Tailscale” plugin from Apps')"; else W="tailscale.com/download"; fi
  echo "  $(t "Hinweis: Tailscale läuft hier nicht ($W). Der Code enthält deshalb die Heimnetz-Adresse." "Note: Tailscale isn't running here ($W), so the code contains the home network address.")"
fi
echo
echo "  $(t 'Verbindungscode – im Haupt-Server unter Einstellungen → Server einfügen:' 'Connection code – paste it on the main server under Settings → Servers:')"
echo
printf '  \033[1m%s\033[0m\n' "$CODE"
echo
echo "  $(t 'Der Code gibt vollen Zugriff auf dieses NAS Pulse – wie ein Passwort behandeln.' 'The code grants full access to this NAS Pulse – treat it like a password.')"
