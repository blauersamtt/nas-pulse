// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 zerokool
'use strict';
/* NAS Pulse – Weboberfläche (ohne externe Bibliotheken) */

/* Sprache: Einstellung des Servers (zwischengespeichert), sonst die des Browsers */
const LANG = (() => {
  try { const v = localStorage.getItem('np-lang'); if (v === 'de' || v === 'en') return v; } catch { /* privat */ }
  return /^de\b/i.test((navigator.languages && navigator.languages[0]) || navigator.language || '') ? 'de' : 'en';
})();
const L = (de, en) => (LANG === 'en' ? en : de);
const LOC = LANG === 'en' ? 'en-GB' : 'de-DE';
document.documentElement.lang = LANG;
// Sprache aus /api/me übernehmen ('' = Browser); lädt neu, wenn sie sich dadurch ändert
function adoptLang(v) {
  try { if (v === 'de' || v === 'en') localStorage.setItem('np-lang', v); else localStorage.removeItem('np-lang'); } catch { return; }
  const eff = v === 'de' || v === 'en' ? v : (/^de\b/i.test((navigator.languages && navigator.languages[0]) || navigator.language || '') ? 'de' : 'en');
  if (eff !== LANG) location.reload();
}

const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const S = { server: localStorage.getItem('np_server') || '', servers: [], localName: '', hubVersion: '', snap: null, page: 'overview', buf: [], open: new Set(), procQ: '', allProcs: null, histRange: 3600, fanRange: 21600, evCat: '',
  hbMetric: 'cpu', live: 'cpu', scope: 'all', h24: null, procSort: 'cpu', force: false, statP: 'month', statD: null, statM: 'cost',
  ws: null, retry: 1000, charts: {}, timer: null, badIcons: new Set(), modalResolve: null };

/* ------------------------------------------------------------------ Formatierung */
function fmtB(b, dec = 1) {
  if (b == null) return '–';
  const u = ['B', 'KB', 'MB', 'GB', 'TB', 'PB']; let i = 0; b = +b;
  while (Math.abs(b) >= 1024 && i < u.length - 1) { b /= 1024; i++; }
  return `${b.toFixed(i && b < 100 ? dec : 0)} ${u[i]}`;
}
function fmtD(b) { // Plattengrößen dezimal wie bei Herstellern
  if (b == null) return '–';
  const u = ['B', 'KB', 'MB', 'GB', 'TB', 'PB']; let i = 0; b = +b;
  while (b >= 1000 && i < u.length - 1) { b /= 1000; i++; }
  return `${b.toFixed(b < 10 && i ? 1 : 0)} ${u[i]}`;
}
const fmtRate = (bps) => (bps == null ? '–' : `${fmtB(bps)}/s`);
function fmtBits(bps) {
  if (bps == null) return '–';
  const v = bps * 8;
  if (v >= 1e9) return `${(v / 1e9).toFixed(2)} Gbit/s`;
  if (v >= 1e6) return `${(v / 1e6).toFixed(1)} Mbit/s`;
  if (v >= 1e3) return `${(v / 1e3).toFixed(0)} kbit/s`;
  return `${v.toFixed(0)} bit/s`;
}
function fmtDur(s) {
  if (s == null || isNaN(s)) return '–';
  s = Math.max(0, Math.round(s));
  if (s < 90) return `${s} s`;
  if (s < 3600) return `${Math.round(s / 60)} min`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ${String(Math.floor((s % 3600) / 60)).padStart(2, '0')} min`;
  return `${Math.floor(s / 86400)} ${L('T', 'd')} ${Math.floor((s % 86400) / 3600)} h`;
}
const now = () => Date.now() / 1000;
const ago = (ts) => (ts ? L(`vor ${fmtDur(now() - ts)}`, `${fmtDur(now() - ts)} ago`) : '–');
const fmtTime = (ts) => new Date(ts * 1000).toLocaleString(LOC, { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
const n1 = (v, d = 1) => (v == null ? '–' : (+v).toLocaleString(LOC, { maximumFractionDigits: d, minimumFractionDigits: d }));
const n0 = (v) => (v == null ? '–' : Math.round(v).toLocaleString(LOC));
const lvl = (p, mid = 50, high = 80) => (p >= high ? 'high' : p >= mid ? 'mid' : 'low');
const bar = (p, cls) => `<div class="bar ${cls ?? lvl(p)}"><i style="width:${Math.min(100, Math.max(0, +p || 0)).toFixed(1)}%"></i></div>`;
const pct = (p, cls) => `<span class="pct ${cls ?? lvl(p)}">${p == null ? '–' : Math.round(p) + '%'}</span>`;
const tcls = (t, warn = 70, crit = 85) => (t == null ? '' : t >= crit ? 't-crit' : t >= warn ? 't-warn' : 't-ok');
const tag = (txt, cls = '') => `<span class="tag ${cls}">${esc(txt)}</span>`;
const KIND = { container: 'Docker', vm: 'VM', system: 'Unraid', kernel: 'Kernel', host: 'Host' };
const onUnraid = () => (S.snap?.host?.kind || 'unraid') !== 'linux';

/* ------------------------------------------------------------------ Symbole (Linien-Icons im 24er-Raster) */
const IC = {
  logo: '<path d="M3 13h4l2.5-6 4 11 2.5-7 1.5 2H21"/>',
  settings: '<path d="M4 6h9M17 6h3M4 12h3M11 12h9M4 18h11M19 18h1"/><circle cx="15" cy="6" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="17" cy="18" r="2"/>',
  overview: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/>',
  cpu: '<rect x="5" y="5" width="14" height="14" rx="2"/><rect x="9" y="9" width="6" height="6" rx="1"/><path d="M9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3"/>',
  memory: '<rect x="2" y="7" width="20" height="10" rx="1.5"/><path d="M6 10.5v3M10 10.5v3M14 10.5v3M18 10.5v3M6 17v3M10 17v3M14 17v3M18 17v3"/>',
  services: '<path d="M21 8 12 3 3 8v8l9 5 9-5z"/><path d="m3 8 9 5 9-5M12 13v8"/>',
  processes: '<path d="M8 6h13M8 12h13M8 18h13M3.5 6h.01M3.5 12h.01M3.5 18h.01"/>',
  network: '<path d="m21 16-4 4-4-4M17 20V4M3 8l4-4 4 4M7 4v16"/>',
  storage: '<path d="M22 12H2"/><path d="M5.5 5.1 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.5-6.9A2 2 0 0 0 16.8 4H7.2a2 2 0 0 0-1.7 1.1z"/><path d="M6 16h.01M10 16h.01"/>',
  power: '<path d="M13 2 3 14h9l-1 8 10-12h-9z"/>',
  security: '<path d="M20 13c0 5-3.5 7.5-7.7 9a1 1 0 0 1-.6 0C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.2-2.7a1.2 1.2 0 0 1 1.6 0C14.5 3.8 17 5 19 5a1 1 0 0 1 1 1z"/>',
  history: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M6.3 17.7l-1.4 1.4M19.1 4.9l-1.4 1.4"/>',
  moon: '<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9z"/>',
  palette: '<path d="M12 2a10 10 0 0 0 0 20c1 0 1.6-.8 1.6-1.7 0-.4-.2-.8-.4-1.1-.3-.3-.5-.7-.5-1.1 0-.9.8-1.7 1.7-1.7h2c3 0 5.6-2.5 5.6-5.5C22 6 17.5 2 12 2z"/><circle cx="7.5" cy="10.5" r="1"/><circle cx="10.5" cy="6.5" r="1"/><circle cx="15.5" cy="7.5" r="1"/>',
  logout: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 16v-4M12 8h.01"/>',
  up: '<path d="m6 11 6-6 6 6M12 19V5"/>',
  right: '<path d="M5 12h14M13 6l6 6-6 6"/>',
  check: '<path d="m5 12 5 5L20 7"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  xc: '<circle cx="12" cy="12" r="9"/><path d="m15 9-6 6M9 9l6 6"/>',
  warn: '<path d="m21.7 18-8-14a2 2 0 0 0-3.4 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.7-3"/><path d="M12 9v4M12 17h.01"/>',
  ok: '<path d="M20 6 9 17l-5-5"/>',
  globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>',
  fans: '<path d="M10.8 16.4a6 6 0 0 1-8.6-7l5.4 1.4a6 6 0 0 1 7-8.6l-1.4 5.4a6 6 0 0 1 8.6 7l-5.4-1.4a6 6 0 0 1-7 8.6l1.4-5.4Z"/><path d="M12 12v.01"/>',
  temp: '<path d="M14 14.8V4a2 2 0 0 0-4 0v10.8a4 4 0 1 0 4 0z"/>',
  // Auswertung & Navigation
  stats: '<path d="M3 3v18h18"/><path d="M7 16v-4M12 16V8M17 16V5"/>',
  chevl: '<path d="m15 18-6-6 6-6"/>',
  chevr: '<path d="m9 18 6-6-6-6"/>',
  download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3"/>',
  // Aktionen
  play: '<path d="M7 4.6v14.8a1 1 0 0 0 1.5.9l11.8-7.4a1 1 0 0 0 0-1.7L8.5 3.7A1 1 0 0 0 7 4.6z"/>',
  pause: '<rect x="6" y="4" width="4" height="16" rx="1"/><rect x="14" y="4" width="4" height="16" rx="1"/>',
  stop: '<rect x="5" y="5" width="14" height="14" rx="2"/>',
  restart: '<path d="M21 12a9 9 0 1 1-9-9c2.5 0 4.9 1 6.7 2.7L21 8"/><path d="M21 3v5h-5"/>',
  logs: '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7z"/><path d="M14 2v5h5M16 13H8M16 17H8M10 9H8"/>',
  unifi: '<path d="M5 12.55a11 11 0 0 1 14.08 0M1.42 9a16 16 0 0 1 21.16 0M8.53 16.11a6 6 0 0 1 6.95 0M12 20h.01"/>',
  router: '<rect x="2" y="14" width="20" height="8" rx="2"/><path d="M6.01 18H6M10.01 18H10M15 10v4M17.84 7.17a4 4 0 0 0-5.66 0M20.66 4.34a8 8 0 0 0-11.31 0"/>',
  lan: '<rect x="16" y="16" width="6" height="6" rx="1"/><rect x="2" y="16" width="6" height="6" rx="1"/><rect x="9" y="2" width="6" height="6" rx="1"/><path d="M5 16v-3a1 1 0 0 1 1-1h12a1 1 0 0 1 1 1v3M12 12V8"/>',
  ap: '<circle cx="12" cy="12" r="2"/><path d="M16.24 7.76a6 6 0 0 1 0 8.49M7.76 16.24a6 6 0 0 1 0-8.49M19.07 4.93a10 10 0 0 1 0 14.14M4.93 19.07a10 10 0 0 1 0-14.14"/>',
  plug: '<path d="M12 22v-5M9 8V2M15 8V2M18 8v5a4 4 0 0 1-4 4h-4a4 4 0 0 1-4-4V8z"/>',
  ext: '<path d="M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
  gauge: '<path d="m12 14 4-4"/><path d="M3.3 19a10 10 0 1 1 17.4 0"/>',
  ram: '<path d="M6 19v-3M10 19v-3M14 19v-3M18 19v-3M8 11V9M12 11V9M16 11V9M2 15h20"/><path d="M2 7a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v1.1a2 2 0 0 0 0 3.8V17a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2v-5.1a2 2 0 0 0 0-3.8z"/>',
  snail: '<path d="M2 13a6 6 0 1 0 12 0 4 4 0 1 0-8 0 2 2 0 0 0 4 0"/><circle cx="10" cy="13" r="8"/><path d="M2 21h12c4.4 0 8-3.6 8-8V7a2 2 0 1 0-4 0v6M18 3l1.1 2.2M22 3l-1.1 2.2"/>',
  quit: '<path d="M12 2v10"/><path d="M18.4 6.6a9 9 0 1 1-12.8 0"/>',
  kill: '<path d="M2.6 16.7A2 2 0 0 1 2 15.3V8.7a2 2 0 0 1 .6-1.4l4.7-4.7A2 2 0 0 1 8.7 2h6.6a2 2 0 0 1 1.4.6l4.7 4.7a2 2 0 0 1 .6 1.4v6.6a2 2 0 0 1-.6 1.4l-4.7 4.7a2 2 0 0 1-1.4.6H8.7a2 2 0 0 1-1.4-.6z"/><path d="m15 9-6 6M9 9l6 6"/>',
  // Arten von Verbrauchern und Prozessen
  monitor: '<rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8M12 17v4"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M2 12h3M19 12h3M4.9 19.1 7 17M17 7l2.1-2.1"/>',
  server: '<rect x="2" y="3" width="20" height="8" rx="2"/><rect x="2" y="13" width="20" height="8" rx="2"/><path d="M6 7h.01M6 17h.01"/>',
  film: '<rect x="2" y="2" width="20" height="20" rx="2"/><path d="M7 2v20M17 2v20M2 12h20M2 7h5M2 17h5M17 17h5M17 7h5"/>',
  media: '<circle cx="12" cy="12" r="10"/><path d="m10 8 6 4-6 4z"/>',
  code: '<path d="m16 18 6-6-6-6M8 6l-6 6 6 6"/>',
  folder: '<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.7-.9l-.8-1.2A2 2 0 0 0 7.9 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2z"/>',
  term: '<path d="m4 17 6-6-6-6M12 19h8"/>',
  sync: '<path d="M21 12a9 9 0 0 0-15.7-6L3 8M3 3v5h5M3 12a9 9 0 0 0 15.7 6L21 16M16 16h5v5"/>',
  db: '<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5v14a9 3 0 0 0 18 0V5M3 12a9 3 0 0 0 18 0"/>',
  activity: '<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>',
};
// Symbol je Prozess/Dienst nach Namen; sonst nach Art des Verbrauchers
const PROC_IC = [[/ffmpeg|handbrake|tdarr|transcod|x26[45]|gst-launch|makemkv/i, 'film'], [/plex|jellyfin|emby|kodi|navidrome/i, 'media'],
  [/^(python|node|java|php|ruby|perl|dotnet|bun|deno|mono)/i, 'code'], [/smbd|nmbd|nfsd|rpc\.|afpd|wsdd|samba/i, 'folder'],
  [/nginx|apache|httpd|caddy|traefik|lighttpd|haproxy/i, 'globe'], [/sshd|^bash$|^sh$|^zsh$|tmux|screen|ttyd/i, 'term'],
  [/rsync|rclone|restic|borg|duplicati|mover|kopia|syncthing|unison|backup/i, 'sync'], [/qemu|libvirt|virtqemud|^kvm/i, 'monitor'],
  [/docker|containerd|runc|tini/i, 'services'], [/mdrecovery|^md\d|shfs|zfs|btrfs|xfs|smartctl|hdparm|emhttp|unraid/i, 'storage'],
  [/^k(worker|softirq|swapd|threadd)|^rcu_|^migration|^irq\//i, 'cpu'], [/mysql|mariadb|postgres|redis|mongo|influx|sqlite|clickhouse/i, 'db'],
  [/^crond?$|systemd|^init$|udevd|rsyslog|dbus|acpid|elogind/i, 'gear']];
const procIcon = (name) => (PROC_IC.find(([r]) => r.test(name || '')) || [])[1] || null;
const KIND_IC = { container: 'services', vm: 'monitor', system: 'gear', kernel: 'cpu', host: 'server' };
const picon = (name) => `<span class="picon" aria-hidden="true">${ico(procIcon(name) || 'activity')}</span>`;
const ico = (k) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${IC[k] || ''}</svg>`;
const SEV_IC = { crit: 'xc', warn: 'warn', info: 'info', ok: 'ok' };
const SEV_TXT = { crit: L('kritisch', 'critical'), warn: L('Warnung', 'Warning'), info: L('Hinweis', 'Hint'), ok: L('in Ordnung', 'OK') };
const sevHtml = (l, sm = false) => `<span class="sev ${esc(l)}${sm ? ' sm' : ''}" title="${SEV_TXT[l] || ''}">${ico(SEV_IC[l] || 'info')}</span>`;
const info = (t) => `<span class="ico-i" title="${esc(t)}" role="note" aria-label="${esc(t)}" tabindex="0">${ico('info')}</span>`;

/* Zahl weich zum neuen Wert zählen lassen (wie die Vorlage) */
const REDUCED = matchMedia('(prefers-reduced-motion: reduce)').matches;
function setNum(el, v, fmt, dur = 900) {
  if (!el) return;
  if (v == null || isNaN(v)) { cancelAnimationFrame(el._raf); el.textContent = '–'; el._v = null; return; }
  const from = el._v ?? 0; el._v = v;
  cancelAnimationFrame(el._raf);
  if (REDUCED || from === v) { el.textContent = fmt(v); return; }
  const t0 = performance.now();
  const step = (t) => { const k = Math.min(1, (t - t0) / dur), e = 1 - (1 - k) ** 3; el.textContent = fmt(from + (v - from) * e); if (k < 1) el._raf = requestAnimationFrame(step); };
  el._raf = requestAnimationFrame(step);
}
const setHtml = (el, h) => { if (el && el._h !== h) { el.innerHTML = h; el._h = h; } };

const initials = (name) => { const p = String(name || '?').split(/[\s\-_.]+/).filter(Boolean); return esc((p.length >= 2 ? p[0][0] + p[1][0] : (p[0] || '?').slice(0, 2)).toUpperCase()); };
const hueOf = (name) => [...(name || '')].reduce((a, c) => a * 31 + c.charCodeAt(0), 7) % 360;
function avatar(name, icon, kind) {
  const hue = hueOf(name);
  if (icon && /^https?:\/\//.test(icon) && !S.badIcons.has(icon))
    return `<img src="${esc(icon)}" alt="" loading="lazy" referrerpolicy="no-referrer" data-fb="${initials(name)}" data-hue="${hue}">`;
  // VMs, Unraid-Dienste, Kernel, Host: Symbol statt Initialen
  const k = kind && kind !== 'container' ? procIcon(name) || KIND_IC[kind] : null;
  if (k) return `<span class="avatar ic" style="--h:${hue}" title="${esc(KIND[kind] || kind)}">${ico(k)}</span>`;
  return `<span class="avatar" style="--h:${hue}">${initials(name)}</span>`;
}
document.addEventListener('error', (e) => {
  const t = e.target;
  if (t.tagName === 'IMG' && t.dataset.fb) {
    S.badIcons.add(t.getAttribute('src'));
    const s = document.createElement('span');
    s.className = 'avatar'; s.style.setProperty('--h', t.dataset.hue); s.textContent = t.dataset.fb;
    t.replaceWith(s);
  }
}, true);

/* ------------------------------------------------------------------ API */
async function api(path, opts = {}) {
  const o = { credentials: 'same-origin', headers: {}, ...opts };
  if (o.body && typeof o.body !== 'string') { o.body = JSON.stringify(o.body); o.headers['Content-Type'] = 'application/json'; }
  if (o.method && o.method !== 'GET') o.headers['X-NP'] = '1';
  o.headers['X-NP-Lang'] = LANG;
  const r = await fetch(apiPath(path), o);
  if (r.status === 401 && !path.includes('login')) { showLogin(); throw new Error(L('Nicht angemeldet', 'Not signed in')); }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || r.statusText);
  return data;
}
function toast(msg, err = false) {
  const t = document.createElement('div');
  t.className = 'toast' + (err ? ' err' : ''); t.textContent = msg;
  $('#toasts').appendChild(t); setTimeout(() => t.remove(), err ? 7000 : 4000);
}


/* ------------------------------------------------------------------ Mehrere Server */
const LOCAL_API = ['/api/remotes', '/api/linkkey', '/api/login', '/api/logout', '/api/me'];
const apiPath = (p) => (S.server && p.startsWith('/api/') && !LOCAL_API.some((x) => p.startsWith(x)) ? `/r/${S.server}${p}` : p);
const curServer = () => S.servers.find((x) => x.id === S.server) || null;
// Adresse des gerade gezeigten Servers (für Links und Backup-Adressen, die der Server selbst aufrufen muss)
const srvOrigin = () => curServer()?.url || location.origin;
const srvHost = () => { try { return new URL(srvOrigin()).hostname; } catch { return location.hostname; } };

const SERVERS = {
  async refresh() {
    try {
      const r = await api('/api/remotes');
      S.servers = r.items || []; S.hubVersion = r.version; if (r.name) S.localName = r.name;
      if (S.server && !curServer()) this.switchTo('');
      this.menu(); this.chrome();
    } catch (e) { console.warn(e); }
  },
  chrome() {
    const b = $('#host-btn'); if (!b) return;
    b.classList.toggle('remote', !!S.server);
    $('#host-chev').classList.toggle('hidden', false);
  },
  menu() {
    const m = $('#srv-menu'); if (!m) return;
    const dot = (x) => `<span class="dot ${x.ok ? 'ok' : x.ok === false ? 'bad' : 'idle'}"></span>`;
    const row = (id, name, sub, x) => `<button type="button" role="menuitemradio" aria-checked="${S.server === id}" data-srv="${esc(id)}">${x ? dot(x) : '<span class="dot ok"></span>'}<span><b>${esc(name)}</b><small>${sub}</small></span>${S.server === id ? ico('check') : ''}</button>`;
    m.innerHTML = row('', S.localName || L('Dieser Server', 'This server'), L('hier installiert', 'installed here'))
      + S.servers.map((x) => row(x.id, x.name, x.ok ? `${esc(x.url.replace(/^https?:\/\//, ''))}${x.latency_ms != null ? ` · ${n0(x.latency_ms)} ms` : ''}${x.version && x.version !== S.hubVersion ? ` · <span class="t-warn">v${esc(x.version)}</span>` : ''}` : `<span class="t-crit">${esc(x.error || L('wird geprüft…', 'checking…'))}</span>`, x)).join('')
      + `<a href="#settings" data-srv-manage>${ico('plus')} ${S.servers.length ? L('Server verwalten', 'Manage servers') : L('Server hinzufügen', 'Add server')}</a>`;
  },
  toggle(open) {
    const m = $('#srv-menu'), b = $('#host-btn');
    const on = open ?? m.classList.contains('hidden');
    if (on) this.menu();
    m.classList.toggle('hidden', !on); b.setAttribute('aria-expanded', on);
  },
  switchTo(id) {
    if (S.server === id) return;
    S.server = id; localStorage.setItem('np_server', id);
    if (S.ws) { S.ws.onclose = null; S.ws.close(); S.ws = null; }
    S.snap = null; S.buf = []; S.allProcs = null; S.open = new Set();
    $('#host-name').textContent = id ? (curServer()?.name || 'Server') : (S.localName || 'Server');
    $('#host-line').textContent = L('verbinde…', 'connecting…'); $('#host-av').textContent = $('#host-name').textContent.slice(0, 2).toUpperCase();
    setHtml($('#alerts-top'), '');
    this.chrome(); this.menu();
    if (S.page === 'settings' || PAGES[S.page]) render();
    connect(); seedBuf();
  },
};
document.addEventListener('click', (e) => {
  const b = e.target.closest('#host-btn');
  if (b) { SERVERS.toggle(); return; }
  const it = e.target.closest('[data-srv]');
  if (it) { SERVERS.toggle(false); SERVERS.switchTo(it.dataset.srv); return; }
  if (e.target.closest('[data-srv-manage]')) { SERVERS.toggle(false); if (S.server) SERVERS.switchTo(''); return; }
  if (!e.target.closest('#srv-menu')) $('#srv-menu')?.classList.add('hidden');
});
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') SERVERS.toggle(false); });

// Einstellungen → Server
const SRVSET = {
  edit: null,
  async load() {
    const box = $('#page [data-slot="sg-servers"]'); if (!box) return;
    if (S.server) {
      box.innerHTML = L(`<div class="muted small">Du siehst gerade <b>${esc(curServer()?.name || '')}</b>. Server verwaltest du auf dem NAS Pulse, bei dem du angemeldet bist: <button class="btn small" data-act="srv:home">zurück zu ${esc(S.localName || 'diesem Server')}</button></div>`,
        `<div class="muted small">You are viewing <b>${esc(curServer()?.name || '')}</b>. Servers are managed on the NAS Pulse you are signed in to: <button class="btn small" data-act="srv:home">back to ${esc(S.localName || 'this server')}</button></div>`);
      return;
    }
    await SERVERS.refresh();
    const e = this.edit;
    setTimeout(() => $('#srv-key')?.addEventListener('input', (ev) => this.code(ev.target.value)), 0);
    box.innerHTML = `${S.servers.length ? `<table class="srvtbl"><thead><tr><th>Server</th><th>${L('Adresse', 'Address')}</th><th>Status</th><th></th></tr></thead><tbody>${S.servers.map((x) => `<tr>
        <td><b>${esc(x.name)}</b>${x.version ? `<div class="muted small">NAS Pulse v${esc(x.version)}${x.version !== S.hubVersion ? L(' – <span class="t-warn">anderer Stand, bitte beide aktualisieren</span>', ' – <span class="t-warn">different version, please update both</span>') : ''}</div>` : ''}</td>
        <td class="small"><code>${esc(x.url)}</code></td>
        <td>${x.ok ? tag(L('verbunden', 'connected'), 'ok') + (x.latency_ms != null ? `<div class="muted small">${n0(x.latency_ms)} ms</div>` : '') : x.ok === false ? `${tag('Problem', 'crit')}<div class="muted small">${esc(x.error || '')}</div>` : tag(L('wird geprüft', 'checking'), 'info')}</td>
        <td class="r nowrap"><button class="btn xs" data-act="srv:edit" data-id="${esc(x.id)}">${L('Ändern', 'Edit')}</button> <button class="btn xs icon ghost" data-act="srv:del" data-id="${esc(x.id)}" aria-label="${L('Server entfernen', 'Remove server')}" data-tip="${L('Server entfernen', 'Remove server')}">${ico('xc')}</button></td></tr>`).join('')}</tbody></table>`
      : L('<div class="muted small mb">Noch kein weiterer Server. Ein zweiter Server (z. B. offsite über Tailscale) braucht dort ebenfalls NAS Pulse – dann hier eintragen.</div>',
        '<div class="muted small mb">No other server yet. A second server (e.g. offsite via Tailscale) needs NAS Pulse installed there too – then add it here.</div>')}
      <div class="srvform"><h3>${e ? L(`„${esc(e.name)}“ ändern`, `Edit “${esc(e.name)}”`) : L('Server hinzufügen', 'Add server')}</h3>
        <label>Name<input type="text" id="srv-name" maxlength="40" placeholder="${L('z. B. Offsite', 'e.g. Offsite')}" value="${esc(e?.name || '')}"></label>
        <label>${L('Adresse', 'Address')} <input type="text" id="srv-url" placeholder="http://100.x.y.z:8765" value="${esc(e?.url || '')}" autocomplete="off" spellcheck="false"></label>
        <label>${L('Verbindungscode oder Schlüssel', 'Connection code or key')} <input type="password" id="srv-key" placeholder="${e ? L('leer lassen = bisheriger Schlüssel', 'leave empty = keep current key') : L('npkc_… aus dem Einrichtungsskript', 'npkc_… from the setup script')}" autocomplete="off" spellcheck="false"></label>
        <div class="sf-actions"><button class="btn small primary" data-act="srv:save">${e ? L('Speichern', 'Save') : L('Verbinden', 'Connect')}</button>${e ? `<button class="btn small ghost" data-act="srv:cancel">${L('Abbrechen', 'Cancel')}</button>` : ''}
          <span class="muted small">${L('Am einfachsten den <b>Verbindungscode</b> einfügen – Name und Adresse füllen sich dann selbst. Den Code gibt das Einrichtungsskript auf dem anderen Server aus (siehe unten).',
            'Easiest is to paste the <b>connection code</b> – name and address then fill in by themselves. The setup script on the other server prints the code (see below).')}</span></div></div>
      <details class="srvhow"><summary>${L('Anderen Server einrichten', 'Set up another server')}</summary>
        <p class="small">${L('Im Terminal des anderen Servers einfügen (Unraid: oben rechts <b>&gt;_</b>, sonst per SSH als root) – installiert NAS Pulse samt Lüftersteuerung und zeigt am Ende den Verbindungscode:',
          'Paste into the terminal of the other server (Unraid: top right <b>&gt;_</b>, otherwise via SSH as root) – installs NAS Pulse including fan control and shows the connection code at the end:')}</p>
        <div class="copyrow"><code id="srv-inst">bash &lt;(wget -qO- https://raw.githubusercontent.com/blauersamtt/nas-pulse/main/unraid/install.sh)</code><button class="btn small" data-act="srv:cpinst">${L('Kopieren', 'Copy')}</button></div>
        <p class="muted small">${L('Ist NAS Pulse dort schon installiert, zeigt derselbe Befehl nur den Code (und schaltet auf Wunsch die Lüftersteuerung frei). Tailscale muss auf beiden Servern laufen.',
          'If NAS Pulse is already installed there, the same command only shows the code (and enables fan control if you want). Tailscale must be running on both servers.')}</p></details>
      <div class="sdiv"></div>
      <h3>${L('Dieses NAS Pulse bei einem anderen einbinden', 'Connect this NAS Pulse to another one')}</h3>
      <div class="muted small mb">${L('Diesen Schlüssel beim anderen NAS Pulse unter Einstellungen → Server eintragen. Er erlaubt vollen Zugriff auf dieses NAS Pulse – wie ein Passwort behandeln.',
        'Enter this key on the other NAS Pulse under Settings → Servers. It grants full access to this NAS Pulse – treat it like a password.')}</div>
      <div class="copyrow"><code id="srv-own">••••••••••••••••••••••••</code><button class="btn small" data-act="srv:show">${L('Anzeigen', 'Show')}</button><button class="btn small" data-act="srv:copy">${L('Kopieren', 'Copy')}</button><button class="btn small ghost" data-act="srv:rotate" data-tip="${L('Alter Schlüssel wird ungültig', 'The old key stops working')}">${L('Neu erzeugen', 'Regenerate')}</button></div>`;
  },
  code(v) {
    v = v.trim(); if (!v.startsWith('npkc_')) return;
    try {
      const b = v.slice(5).replace(/-/g, '+').replace(/_/g, '/');
      const j = JSON.parse(decodeURIComponent(escape(atob(b + '==='.slice((b.length + 3) % 4)))));
      if (j.u && !$('#srv-url').value) $('#srv-url').value = j.u;
      if (j.n && !$('#srv-name').value) $('#srv-name').value = j.n;
      toast(L('Verbindungscode erkannt – jetzt „Verbinden“', 'Connection code recognized – now click “Connect”'));
    } catch { /* der Server prüft den Code beim Verbinden */ }
  },
  async act(a, d) {
    if (a === 'home') return SERVERS.switchTo('');
    if (a === 'cpinst') { try { await navigator.clipboard.writeText($('#srv-inst').textContent); toast(L('Befehl kopiert', 'Command copied')); } catch { toast(L('Bitte markieren und kopieren', 'Please select and copy'), true); } return; }
    if (a === 'edit') { this.edit = S.servers.find((x) => x.id === d.id) || null; return this.load(); }
    if (a === 'cancel') { this.edit = null; return this.load(); }
    if (a === 'del') {
      const x = S.servers.find((y) => y.id === d.id);
      if (!confirm(L(`Server „${x?.name}“ entfernen? Auf dem Server selbst bleibt NAS Pulse unverändert.`, `Remove server “${x?.name}”? NAS Pulse on that server itself stays unchanged.`))) return;
      try { await api(`/api/remotes/${encodeURIComponent(d.id)}`, { method: 'DELETE' }); toast(L('Entfernt', 'Removed')); this.load(); } catch (e) { toast(e.message, true); }
      return;
    }
    if (a === 'save') {
      const body = { name: $('#srv-name').value, url: $('#srv-url').value, key: $('#srv-key').value, id: this.edit?.id };
      toast(L('Verbinde…', 'Connecting…'));
      try { await api('/api/remotes', { method: 'POST', body }); toast(this.edit ? L('Gespeichert', 'Saved') : L('Verbunden – oben links beim Namen umschalten', 'Connected – switch via the name at the top left')); this.edit = null; this.load(); }
      catch (e) { toast(e.message, true); }
      return;
    }
    if (a === 'show' || a === 'copy' || a === 'rotate') {
      try {
        if (a === 'rotate' && !confirm(L('Neuen Schlüssel erzeugen? Andere NAS Pulse, die diesen Server eingebunden haben, verlieren den Zugriff, bis du dort den neuen einträgst.', 'Generate a new key? Other NAS Pulse instances connected to this server lose access until you enter the new key there.'))) return;
        const r = a === 'rotate' ? await api('/api/linkkey/rotate', { method: 'POST' }) : await api('/api/linkkey', { headers: { 'X-NP': '1' } });
        $('#srv-own').textContent = r.key;
        if (a === 'copy') { await navigator.clipboard.writeText(r.key); toast(L('Schlüssel kopiert', 'Key copied')); }
        if (a === 'rotate') toast(L('Neuer Schlüssel erzeugt', 'New key generated'));
      } catch (e) { toast(e.message || L('Kopieren nicht möglich – bitte anzeigen und markieren', 'Copying not possible – please show and select'), true); }
    }
  },
};

/* ------------------------------------------------------------------ Modal */
function modal(html, wide = false) {
  const b = $('#modal-box'); b.className = 'modal-box' + (wide ? ' wide' : ''); b.innerHTML = html;
  $('#modal').classList.remove('hidden'); return b;
}
function closeModal(val = null) {
  $('#modal').classList.add('hidden'); $('#modal-box').innerHTML = '';
  const r = S.modalResolve; S.modalResolve = null; if (r) r(val);
}
function confirmModal(title, text, ok = 'OK', danger = false) {
  return new Promise((res) => {
    S.modalResolve = res;
    modal(`<h3>${esc(title)}</h3><p>${esc(text)}</p><div class="acts"><button class="btn" data-modal="cancel">${L('Abbrechen', 'Cancel')}</button>
      <button class="btn ${danger ? 'danger' : 'primary'}" data-modal="ok">${esc(ok)}</button></div>`);
  });
}
function promptModal(title, text, def = '') {
  return new Promise((res) => {
    S.modalResolve = res;
    const b = modal(`<h3>${esc(title)}</h3><p>${esc(text)}</p><input type="text" id="prompt-in" value="${esc(def)}" style="width:100%">
      <div class="acts"><button class="btn" data-modal="cancel">${L('Abbrechen', 'Cancel')}</button><button class="btn primary" data-modal="prompt">OK</button></div>`);
    const i = $('#prompt-in', b); i.focus(); i.select();
    i.addEventListener('keydown', (e) => { if (e.key === 'Enter') closeModal(i.value); });
  });
}
$('#modal').addEventListener('click', (e) => {
  if (e.target.id === 'modal') return closeModal(null);
  const m = e.target.closest('[data-modal]'); if (!m) return;
  const k = m.dataset.modal;
  closeModal(k === 'ok' ? true : k === 'prompt' ? $('#prompt-in').value : k === 'cancel' ? (S.modalResolve ? null : null) : null);
});
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') { if (!$('#modal').classList.contains('hidden')) closeModal(null); palettePop(false); }
  if ((e.key === 'Enter' || e.key === ' ') && e.target.matches?.('.tile[data-go]')) { e.preventDefault(); location.hash = e.target.dataset.go; }
});

/* ------------------------------------------------------------------ Diagramme */
const niceMax = (v) => { const p = 10 ** Math.floor(Math.log10(v)); const n = v / p; return ([1, 1.2, 1.6, 2, 2.4, 3, 4, 5, 6, 8, 10].find((x) => n <= x + 1e-9) || 10) * p; };
// Farben aus den CSS-Tokens lesen, damit Palette und Hell/Dunkel auch im Canvas gelten
const tok = (c, cs = getComputedStyle(document.documentElement)) => { const m = /^var\((--[\w-]+)\)$/.exec(c || ''); return m ? cs.getPropertyValue(m[1]).trim() : c; };
function withA(c, a) {
  if (c.startsWith('#')) { let h = c.slice(1); if (h.length === 3) h = [...h].map((x) => x + x).join(''); const n = parseInt(h.slice(0, 6), 16); return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`; }
  const m = /rgba?\(([^)]+)\)/.exec(c); if (m) { const p = m[1].split(',').map((s) => s.trim()); return `rgba(${p[0]},${p[1]},${p[2]},${a})`; }
  return c;
}
class Chart {
  constructor(canvas, o = {}) {
    this.c = canvas; this.o = o; this.series = []; this.hx = null;
    canvas.addEventListener('mousemove', (e) => { this.hx = e.clientX - canvas.getBoundingClientRect().left; this.draw(); });
    canvas.addEventListener('mouseleave', () => { this.hx = null; this.draw(); });
  }
  set(series) { this.series = series; this.draw(); }
  draw() {
    const c = this.c, o = this.o, dpr = window.devicePixelRatio || 1, W = c.clientWidth, H = c.clientHeight;
    if (!W || !H) return;
    if (c.width !== Math.round(W * dpr) || c.height !== Math.round(H * dpr)) { c.width = Math.round(W * dpr); c.height = Math.round(H * dpr); }
    const x = c.getContext('2d'); x.setTransform(dpr, 0, 0, dpr, 0, 0); x.clearRect(0, 0, W, H);
    const mini = !!o.mini, L = mini ? 0 : 54, R = mini ? 0 : 10, T = mini ? 2 : 8, B = mini ? 0 : 20;
    const all = this.series.flatMap((s) => s.data.filter((p) => p[1] != null));
    const cs = getComputedStyle(document.documentElement), CF = tok('var(--faint)', cs), CL = tok('var(--line-2)', cs);
    x.font = `600 11px ${getComputedStyle(document.body).fontFamily}`;
    if (!all.length) { if (!mini) { x.fillStyle = CF; x.fillText(LANG === 'en' ? 'No data yet' : 'Noch keine Daten', L + 10, H / 2); } return; } // L ist hier der linke Rand, nicht die Übersetzungsfunktion
    let t1 = Math.max(...all.map((p) => p[0])), t0 = Math.min(...all.map((p) => p[0]));
    if (o.span) { t1 = Math.max(t1, now()); t0 = t1 - o.span; }
    if (t1 <= t0) t1 = t0 + 1;
    const vmin = o.min ?? 0;
    let vmax = o.max ?? niceMax(Math.max(...all.map((p) => p[1])) * 1.1 || 1);
    if (vmax <= vmin) vmax = vmin + 1;
    const X = (t) => L + ((t - t0) / (t1 - t0)) * (W - L - R), Y = (v) => T + (1 - (v - vmin) / (vmax - vmin)) * (H - T - B);
    if (!mini) {
      x.strokeStyle = CL; x.fillStyle = CF; x.lineWidth = 1; x.textAlign = 'right'; x.setLineDash([3, 4]);
      for (let i = 0; i <= 4; i++) {
        const v = vmin + ((vmax - vmin) * i) / 4, y = Math.round(Y(v)) + 0.5;
        x.beginPath(); x.moveTo(L, y); x.lineTo(W - R, y); x.stroke();
        x.fillText((o.fmt || n0)(v), L - 8, y + 4);
      }
      x.setLineDash([]); x.textAlign = 'center';
      const long = t1 - t0 > 2 * 86400;
      for (let i = 0; i <= 4; i++) {
        const t = t0 + ((t1 - t0) * i) / 4, d = new Date(t * 1000);
        const lab = long ? d.toLocaleDateString(LOC, { day: '2-digit', month: '2-digit' }) + ' ' + d.toLocaleTimeString(LOC, { hour: '2-digit' }) + 'h'
          : d.toLocaleTimeString(LOC, { hour: '2-digit', minute: '2-digit' });
        x.fillText(lab, Math.min(Math.max(X(t), L + 20), W - R - 20), H - 5);
      }
    }
    for (const s of this.series) {
      const pts = s.data.filter((p) => p[1] != null && p[0] >= t0);
      if (!pts.length) continue;
      // Lücken (Server aus, Container neu erstellt …) nicht überbrücken. Live-Daten mischen 2-s- und 10-s-Werte,
      // darum zählt der grössere übliche Abstand (90 %-Wert) und eine Untergrenze von 30 s, nicht der häufigste.
      let gap = o.gap;
      if (!gap) {
        const d = pts.slice(1).map((p, i) => p[0] - pts[i][0]).sort((a, b) => a - b);
        gap = d.length ? Math.max(d[Math.floor(d.length * 0.9)] * 3, 30) : Infinity;
      }
      const segs = [[]];
      pts.forEach((p, i) => { if (i && p[0] - pts[i - 1][0] > gap) segs.push([]); segs[segs.length - 1].push(p); });
      const col = tok(s.color, cs);
      for (const seg of segs) {
        x.beginPath();
        seg.forEach((p, i) => { const px = X(p[0]), py = Y(Math.min(p[1], vmax)); i ? x.lineTo(px, py) : x.moveTo(px, py); });
        if (seg.length === 1) x.lineTo(X(seg[0][0]) + 1.5, Y(Math.min(seg[0][1], vmax)));
        x.strokeStyle = col; x.lineWidth = mini ? 1.4 : 2.2; x.lineJoin = 'round'; x.lineCap = 'round'; x.stroke();
        if (s.fill) {
          x.lineTo(X(seg[seg.length - 1][0]), Y(vmin)); x.lineTo(X(seg[0][0]), Y(vmin)); x.closePath();
          const g = x.createLinearGradient(0, T, 0, H - B); g.addColorStop(0, withA(col, 0.26)); g.addColorStop(1, withA(col, 0.01));
          x.fillStyle = g; x.fill();
        }
      }
    }
    if (this.hx != null && !mini && this.hx > L) {
      const t = t0 + ((this.hx - L) / (W - L - R)) * (t1 - t0);
      x.strokeStyle = CL; x.setLineDash([3, 3]); x.beginPath(); x.moveTo(this.hx + 0.5, T); x.lineTo(this.hx + 0.5, H - B); x.stroke(); x.setLineDash([]);
      const rows = [new Date(t * 1000).toLocaleString(LOC, { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', second: t1 - t0 < 3600 ? '2-digit' : undefined })];
      const cols = [null];
      for (const s of this.series) {
        let best = null;
        for (const p of s.data) if (p[1] != null && (!best || Math.abs(p[0] - t) < Math.abs(best[0] - t))) best = p;
        if (best) { rows.push(`${s.label}: ${(o.fmt || n0)(best[1])}`); cols.push(tok(s.color, cs)); }
      }
      const w = Math.max(...rows.map((r) => x.measureText(r).width)) + 34, h = rows.length * 17 + 12;
      const bx = this.hx + w + 12 > W ? this.hx - w - 10 : this.hx + 10;
      const pill = tok('var(--pill)', cs), onp = tok('var(--on-pill)', cs);
      x.fillStyle = pill; x.beginPath(); if (x.roundRect) x.roundRect(bx, T, w, h, 10); else x.rect(bx, T, w, h); x.fill();
      x.textAlign = 'left';
      rows.forEach((r, i) => {
        const y = T + 19 + i * 17;
        if (cols[i]) { x.fillStyle = cols[i]; x.beginPath(); if (x.roundRect) x.roundRect(bx + 10, y - 8, 9, 9, 2.5); else x.rect(bx + 10, y - 8, 9, 9); x.fill(); x.strokeStyle = withA(onp, 0.35); x.lineWidth = 1; x.stroke(); }
        x.fillStyle = onp; x.globalAlpha = i ? 1 : 0.7; x.fillText(r, bx + (cols[i] ? 26 : 10), y); x.globalAlpha = 1;
      });
    }
  }
}
const legend = (items) => `<div class="legend">${items.map(([l, c]) => `<span><i style="background:${c}"></i>${esc(l)}</span>`).join('')}</div>`;
function chart(id, o) {
  const c = document.getElementById(id); if (!c) return null;
  if (!S.charts[id] || S.charts[id].c !== c) S.charts[id] = new Chart(c, o);
  else if (o && Object.keys(o).length) S.charts[id].o = o; // z. B. neuer Zeitraum → neue Lückenschwelle
  return S.charts[id];
}
const COL = { cpu: 'var(--c1)', io: 'var(--c3)', temp: 'var(--c4)', pkg: 'var(--c5)', ups: 'var(--c3)', rx: 'var(--c1)', tx: 'var(--c4)', lat: 'var(--c3)', mem: 'var(--c2)', temp2: 'var(--c5)' };
const PAL = ['var(--c1)', 'var(--c4)', 'var(--c3)', 'var(--c5)', 'var(--c2)'];

/* ------------------------------------------------------------------ Bausteine der Vorlage */
// Segment-Umschalter: die Pille gleitet nur auf der x-Achse
const seg = (name, items, cur) => {
  const i = Math.max(0, items.findIndex(([v]) => String(v) === String(cur)));
  return `<div class="seg" data-seg="${name}" style="--n:${items.length};--i:${i}" role="group">${items.map(([v, l]) =>
    `<button type="button" data-v="${esc(v)}" class="${String(v) === String(cur) ? 'on' : ''}" aria-pressed="${String(v) === String(cur)}">${esc(l)}</button>`).join('')}</div>`;
};
const delta = (d, unit, title) => (d == null || isNaN(d) ? '' :
  `<span class="delta ${d < 0 ? 'dn' : ''}" title="${esc(title || '')}">${ico('up')}${n1(Math.abs(d), Math.abs(d) < 10 ? 1 : 0)}${unit}</span>`);

// Farbige Kennzahl-Kacheln mit Mini-Grafik; DOM bleibt stehen, damit Zahlen und Balken animieren
function tiles(slot, specs) {
  const box = document.querySelector(`#page [data-slot="${slot}"]`); if (!box) return;
  const key = specs.map((t) => t.id).join('|');
  if (box._key !== key) {
    box._key = key;
    box.innerHTML = specs.map((t, i) => `<article class="tile t-${t.tone} s3 land" style="--i:${i}" data-go="${t.go}" data-tile="${t.id}" tabindex="0" role="link">
      <h3>${esc(t.label)} ${info(t.tip)}</h3>
      <div class="row"><div style="min-width:0"><p class="v"><span class="n">–</span><small class="u"></small></p><div class="sub"></div></div><div class="viz" aria-hidden="true"></div></div>
      <div class="more">${esc(t.more)} ${ico('right')}</div></article>`).join('');
  }
  for (const t of specs) {
    const el = box.querySelector(`[data-tile="${t.id}"]`);
    setNum(el.querySelector('.n'), t.value, t.fmt, 1100);
    el.querySelector('.u').textContent = t.unit || '';
    setHtml(el.querySelector('.sub'), t.sub || '');
    el.classList.toggle('alarm', !!t.alarm);
    viz(el.querySelector('.viz'), t.viz);
  }
}
function viz(box, v) {
  if (!box || !v) return;
  const n = (v.values || []).length, key = `${v.type}:${n}`;
  if (box._type !== key) {
    box._type = key;
    if (v.type === 'bars') box.innerHTML = `<span class="mbars">${'<span><i></i></span>'.repeat(n)}</span>`;
    else if (v.type === 'eq') box.innerHTML = `<span class="eq">${'<span><i></i></span>'.repeat(n)}</span>`;
    else if (v.type === 'ring') box.innerHTML = `<span class="ring"><svg viewBox="0 0 44 44"><circle cx="22" cy="22" r="17" fill="none" stroke-width="5" style="stroke:var(--well)"/>
      <circle class="arc" cx="22" cy="22" r="17" fill="none" stroke-width="5" style="stroke:var(--c3)" stroke-linecap="round" pathLength="100" stroke-dasharray="100" stroke-dashoffset="100"/></svg><b></b></span>`;
    else if (v.type === 'spark') box.innerHTML = `<svg class="spark" viewBox="0 0 84 40"><path class="a" style="fill:var(--c1);opacity:.2"/>
      <path class="l" fill="none" style="stroke:var(--c1);transition:stroke-dashoffset 1.3s var(--inout)" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" pathLength="1" stroke-dasharray="1" stroke-dashoffset="1"/>
      <circle r="3.2" stroke-width="2.2" style="fill:var(--surface);stroke:var(--c1)"/></svg>`;
    void box.offsetWidth; // Startzustand übernehmen, damit die erste Änderung animiert
  }
  if (v.type === 'bars' || v.type === 'eq') {
    const max = v.max || Math.max(1e-9, ...v.values), f = v.type === 'bars' ? 0.92 : 1;
    box.querySelectorAll('i').forEach((i, k) => { i.style.transform = `translateY(${(1 - Math.min(1, ((v.values[k] || 0) / max) * f)) * 100}%)`; });
  } else if (v.type === 'ring') {
    box.querySelector('.arc').style.strokeDashoffset = 100 - Math.max(0, Math.min(100, v.value || 0));
    box.querySelector('b').textContent = `${Math.round(v.value || 0)}%`;
  } else if (v.type === 'spark') {
    const vals = v.values.length > 1 ? v.values : [0, 0];
    const lo = Math.min(...vals) * 0.9, rng = Math.max(...vals) - lo || 1;
    const xy = vals.map((y, i) => [4 + (i * 76) / (vals.length - 1), 34 - ((y - lo) / rng) * 28]);
    const d = xy.map(([a, b], i) => `${i ? 'L' : 'M'}${a.toFixed(1)} ${b.toFixed(1)}`).join(' ');
    box.querySelector('.l').setAttribute('d', d); box.querySelector('.l').style.strokeDashoffset = 0;
    box.querySelector('.a').setAttribute('d', `${d} L80 40 L4 40 Z`);
    const c = box.querySelector('circle'), e = xy[xy.length - 1]; c.setAttribute('cx', e[0].toFixed(1)); c.setAttribute('cy', e[1].toFixed(1));
  }
}

// Halbrund-Tacho: ein Wert treibt Bogen, Knopf, Striche und Zahl
function gauge(box, score, id) {
  if (!box) return;
  if (!box._g) {
    box._g = 1;
    const ticks = Array.from({ length: 31 }, (_, i) => {
      const a = Math.PI - (i / 30) * Math.PI, r1 = 104, r2 = i % 5 === 0 ? 113 : 109;
      return `<line class="tick" x1="${(120 + r1 * Math.cos(a)).toFixed(1)}" y1="${(125 - r1 * Math.sin(a)).toFixed(1)}" x2="${(120 + r2 * Math.cos(a)).toFixed(1)}" y2="${(125 - r2 * Math.sin(a)).toFixed(1)}"/>`;
    }).join('');
    const ARC = 'M30 125 A90 90 0 0 1 210 125';
    box.innerHTML = `<div class="gauge"><svg viewBox="0 0 240 136" role="img" aria-label="${L('Wert', 'Value')}">
      <defs><linearGradient id="gg-${id}" x1="0" x2="1" y1="0" y2="0"><stop offset="0" style="stop-color:var(--c2)"/><stop offset=".55" style="stop-color:var(--c1)"/><stop offset="1" style="stop-color:var(--c4)"/></linearGradient></defs>
      <g>${ticks}</g><path d="${ARC}" fill="none" stroke-width="16" stroke-linecap="round" style="stroke:var(--well)"/>
      <path class="arc" d="${ARC}" fill="none" stroke="url(#gg-${id})" stroke-width="16" stroke-linecap="round" pathLength="1" stroke-dasharray="1 2" stroke-dashoffset="1"/>
      <g class="knob"><circle cx="30" cy="125" r="10" stroke-width="3" style="fill:var(--surface);stroke:var(--primary)"/><circle cx="30" cy="125" r="4" style="fill:var(--primary)"/></g></svg>
      <div class="fig"><b>–</b><small>${L('von 100 Punkten', 'out of 100 points')}</small></div></div>`;
    void box.offsetWidth;
  }
  const v = score == null ? 0 : Math.max(0, Math.min(100, score));
  box.querySelector('.arc').style.strokeDashoffset = 1 - v / 100;
  box.querySelector('.knob').style.transform = `rotate(${v * 1.8}deg)`;
  const lit = score == null ? -1 : Math.round((v / 100) * 30);
  box.querySelectorAll('.tick').forEach((t, i) => t.classList.toggle('on', i <= lit));
  box.querySelector('svg').setAttribute('aria-label', score == null ? L('noch nicht geprüft', 'not checked yet') : L(`${Math.round(v)} von 100 Punkten`, `${Math.round(v)} out of 100 points`));
  setNum(box.querySelector('.fig b'), score, n0, 1700);
}
const scoreTag = (v) => (v == null ? '' : v >= 85 ? tag(L('gut', 'good'), 'ok') : v >= 60 ? tag(L('mittel', 'fair'), 'warn') : tag(L('kritisch', 'critical'), 'crit'));

// Säulen mit wanderndem Fokus (Linse) und mitfahrendem Tooltip
function hbars(box, cols, o) {
  if (!box) return;
  const n = cols.length;
  if (box._n !== n) {
    box._n = n; box._pinned = null; box._shown = o.pin ?? n - 1; box.classList.add('hb-idle');
    box.innerHTML = `<div class="hb"><div class="hb-plot"><div class="hb-axis">${'<div><i></i><span></span></div>'.repeat(5)}</div>
      <div class="hb-avg"><span></span></div>
      <div class="hb-cols" style="--n:${n}" role="group">
        <div class="hb-lens"><span class="pillw"><span class="fill"><i class="cap"></i></span></span></div>
        ${cols.map((_, i) => `<button type="button" class="hb-col" data-i="${i}"><span class="pillw"><span class="fill"></span></span><span class="lbl"></span></button>`).join('')}
        <div class="hb-tip"><div class="tip"></div></div></div></div></div>`;
    const area = box.querySelector('.hb-cols');
    const at = (x) => { const r = area.getBoundingClientRect(); return Math.max(0, Math.min(n - 1, Math.floor(((x - r.left) / r.width) * n))); };
    const idle = (on) => box.classList.toggle('hb-idle', on);
    area.addEventListener('pointermove', (e) => { if (e.pointerType === 'mouse') { const i = at(e.clientX); idle(false); if (i !== box._shown) hbShow(box, i); } });
    area.addEventListener('pointerleave', () => { if (box._pinned == null) idle(true); else hbShow(box, box._pinned); });
    area.addEventListener('click', (e) => {
      const i = at(e.clientX);
      if (box._pinned === i) { box._pinned = null; if (e.pointerType !== 'mouse') idle(true); return; }
      box._pinned = i; idle(false); hbShow(box, i);
    });
    area.addEventListener('focusin', (e) => { const b = e.target.closest('.hb-col'); if (b && e.target.matches(':focus-visible')) { idle(false); hbShow(box, +b.dataset.i); } });
    area.addEventListener('focusout', () => { if (box._pinned == null && !area.matches(':hover')) idle(true); });
    document.addEventListener('pointerdown', (e) => { if (box.isConnected && !area.contains(e.target) && box._pinned != null) { box._pinned = null; idle(true); } });
    area.addEventListener('keydown', (e) => {
      const d = { ArrowRight: 1, ArrowLeft: -1 }[e.key]; if (!d) return;
      e.preventDefault(); box._pinned = Math.max(0, Math.min(n - 1, box._shown + d)); idle(false); area.querySelectorAll('.hb-col')[box._pinned].focus(); hbShow(box, box._pinned);
    });
    void box.offsetWidth;
  }
  box._cols = cols; box._o = o;
  box.querySelectorAll('.hb-axis span').forEach((s, i) => { s.textContent = o.fmtAxis(o.max * (1 - i / 4)); });
  box.querySelectorAll('.hb-col').forEach((c, i) => {
    const v = cols[i].v;
    c.querySelector('.fill').style.transform = `translateY(${v == null ? 100 : (1 - Math.min(1, v / o.max)) * 100}%)`;
    c.querySelector('.fill').style.transitionDelay = box._drawn ? `${i * 15}ms` : `${300 + i * 35}ms`;
    c.querySelector('.lbl').textContent = cols[i].label;
    c.setAttribute('aria-label', cols[i].aria); c.tabIndex = i === (box._pinned ?? box._shown) ? 0 : -1;
  });
  box._drawn = true;
  const H = box.querySelector('.hb-plot').clientHeight || 230, avg = box.querySelector('.hb-avg');
  avg.classList.toggle('hidden', o.avg == null);
  if (o.avg != null) { avg.style.transform = `translateY(${H * (1 - Math.min(1, o.avg / o.max))}px)`; avg.querySelector('span').textContent = o.avgLabel; }
  hbShow(box, box._shown);
}
function hbShow(box, i) {
  box._shown = i;
  const c = box._cols[i], o = box._o, n = box._n;
  box.querySelectorAll('.hb-col').forEach((el, k) => el.classList.toggle('on', k === i));
  const lens = box.querySelector('.hb-lens'), fy = c.v == null ? 100 : (1 - Math.min(1, c.v / o.max)) * 100;
  lens.style.transform = `translateX(${i * 100}%)`;
  lens.querySelector('.fill').style.transform = `translateY(${fy}%)`;
  const H = box.querySelector('.hb-plot').clientHeight || 230, tip = box.querySelector('.hb-tip'), inner = tip.firstElementChild;
  inner.innerHTML = c.tip;
  const top = Math.max(-10, (H * fy) / 100 - (inner.offsetHeight || 80) - 14);
  tip.style.transform = `translate(${i * 100}%, ${top}px)`;
  inner.style.transform = `translateX(-${10 + (i / Math.max(1, n - 1)) * 80}%)`;
}

// Ring: Anteile an der gesamten CPU, freier Rest bleibt als Spur sichtbar
function donut(box, parts, mid, sub) {
  if (!box) return;
  if (box._n !== parts.length) {
    box._n = parts.length;
    box.innerHTML = `<div class="donut-wrap"><div class="donut"><svg viewBox="0 0 150 150"><circle cx="75" cy="75" r="60" fill="none" stroke-width="18" style="stroke:var(--well)"/>
      ${parts.map(() => '<circle class="seg" cx="75" cy="75" r="60" fill="none" stroke-width="18" pathLength="100" stroke-dasharray="0 100" stroke-dashoffset="0"/>').join('')}</svg>
      <div class="mid"><b>–</b><small></small></div></div><div class="dlegend"></div></div>`;
    void box.offsetWidth;
  }
  let start = 0;
  box.querySelectorAll('circle.seg').forEach((c, i) => {
    const p = parts[i], len = Math.max(0, Math.min(100 - start, p.v));
    c.style.stroke = p.color; c.style.strokeDasharray = `${Math.max(0, len - (len > 1.2 ? 0.8 : 0))} ${100 - Math.max(0, len - 0.8)}`; c.style.strokeDashoffset = -start;
    start += len;
  });
  setNum(box.querySelector('.mid b'), mid, (v) => `${n0(v)} %`);
  box.querySelector('.mid small').textContent = sub;
  setHtml(box.querySelector('.dlegend'), parts.filter((p) => p.v > 0.05 || p.always).map((p) => `<div><i style="background:${p.color}"></i><span title="${esc(p.label)}">${esc(p.label)}</span><em>${n1(p.v)} %</em></div>`).join(''));
}

// Heatmap Wochentag × Tageszeit
const DAYS = L(['Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So'], ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']);
const PARTS = L(['0–6 Uhr', '6–12 Uhr', '12–18 Uhr', '18–24 Uhr'], ['0–6 h', '6–12 h', '12–18 h', '18–24 h']);
function heatmap(box, grid, fmt) {
  if (!box) return '';
  const flat = grid.flat().filter((v) => v != null), max = Math.max(1e-9, ...flat);
  const lvl = (v) => (v == null || v <= 0 ? 0 : Math.max(1, Math.ceil((v / max) * 4)));
  let k = 0;
  box.innerHTML = `<div class="heat" role="img"><span></span>${DAYS.map((d) => `<span class="d">${d}</span>`).join('')}
    ${grid.map((row, r) => `<span>${PARTS[r]}</span>${row.map((v, c) => `<i style="background:var(--heat-${lvl(v)});--k:${k++}" data-tip="${esc(`${DAYS[c]} · ${PARTS[r]}: ${v == null ? L('keine Daten', 'no data') : fmt(v)}`)}"></i>`).join('')}`).join('')}</div>`;
  let best = null;
  grid.forEach((row, r) => row.forEach((v, c) => { if (v != null && (!best || v > best.v)) best = { v, r, c }; }));
  box.firstElementChild.setAttribute('aria-label', best ? L(`Am meisten Last: ${DAYS[best.c]} ${PARTS[best.r]} mit ${fmt(best.v)}`, `Highest load: ${DAYS[best.c]} ${PARTS[best.r]} at ${fmt(best.v)}`) : L('Noch keine Daten', 'No data yet'));
  return best;
}
// schwebender Tooltip für alles mit data-tip
document.addEventListener('pointerover', (e) => {
  const t = e.target.closest?.('[data-tip]'), f = $('#ftip');
  if (!t) { f.classList.add('hidden'); return; }
  const r = t.getBoundingClientRect();
  f.textContent = t.dataset.tip; f.style.left = `${r.left + r.width / 2}px`; f.style.top = `${r.top - 8}px`; f.classList.remove('hidden');
});

/* ------------------------------------------------------------------ Bausteine */
// Bereiche mit data-hold bleiben stehen, solange die Maus darüber ist (oder kurz nach einem Tipp),
// damit Zeilen und Knöpfe nicht unter dem Zeiger wegspringen. data-grow: Höhe schrumpft erst nach 15 s.
let lastPointer = 'mouse';
document.addEventListener('pointermove', (e) => { lastPointer = e.pointerType; }, { passive: true, capture: true });
document.addEventListener('pointerdown', (e) => {
  lastPointer = e.pointerType;
  const h = e.target.closest?.('[data-hold]');
  if (h && e.pointerType !== 'mouse') { h._holdUntil = Date.now() + 5000; clearTimeout(h._holdT); h._holdT = setTimeout(() => flushSlot(h), 5100); }
}, true);
function heldSlot(el) {
  if (S.force || el.dataset.hold == null || el._h == null) return false;
  return (lastPointer === 'mouse' && el.matches(':hover')) || Date.now() < (el._holdUntil || 0) || !!el.querySelector(':focus-visible');
}
function applySlot(el, html) {
  el.innerHTML = html; el._h = html; el._pending = null; el.classList.remove('held');
  if (el.dataset.grow == null) return;
  el.style.minHeight = '';
  const h = el.offsetHeight, t = Date.now();
  if (S.force || h >= (el._minH || 0)) { el._minH = h; el._small = 0; }
  else if (!el._small) el._small = t;
  else if (t - el._small > 15000) { el._minH = h; el._small = 0; }
  el.style.minHeight = `${el._minH}px`;
}
function flushSlot(el) { if (el._pending != null && !heldSlot(el)) applySlot(el, el._pending); }
function setSlot(name, html) {
  const el = document.querySelector(`#page [data-slot="${name}"]`);
  if (!el || el._h === html) return;
  if (heldSlot(el)) {
    el._pending = html; el.classList.add('held');
    if (!el._holdInit) { el._holdInit = true; el.addEventListener('mouseleave', () => flushSlot(el)); el.addEventListener('focusout', () => setTimeout(() => flushSlot(el), 0)); }
    return;
  }
  applySlot(el, html);
}
// Aktualisierung, die der Nutzer selbst ausgelöst hat (Zeile aufklappen, Filter): sofort zeigen
function forceUpdate() { if (!S.snap) return; S.force = true; try { PAGES[S.page].update(S.snap); } finally { S.force = false; } }

// Stabile Reihenfolge: neu sortiert wird nur alle 10 s; Neues kommt unten dazu,
// Verschwundenes bleibt 20 s ausgegraut stehen, statt die Liste nachrutschen zu lassen.
const ST = {};
function sticky(key, items, idf, score, { every = 10, linger = 20 } = {}) {
  const st = ST[key] || (ST[key] = { order: [], ts: 0, seen: new Map() });
  const t = now(), cur = new Map();
  for (const it of items) { const k = idf(it); cur.set(k, it); st.seen.set(k, { t, it }); }
  for (const [k, v] of st.seen) if (!cur.has(k) && t - v.t > linger) st.seen.delete(k);
  const val = (k) => cur.get(k) || { ...st.seen.get(k).it, _stale: true };
  const sc = (k) => (cur.has(k) ? score(cur.get(k)) : -1e12);
  let ids;
  if (S.force || !st.order.length || t - st.ts >= every) { ids = [...st.seen.keys()].sort((a, b) => sc(b) - sc(a)); st.ts = t; }
  else {
    const known = new Set(st.order);
    ids = st.order.filter((k) => st.seen.has(k)).concat([...st.seen.keys()].filter((k) => !known.has(k)).sort((a, b) => sc(b) - sc(a)));
  }
  st.order = ids;
  return ids.map(val);
}

const dattrs = (d) => Object.entries(d).map(([k, v]) => `data-${k}="${esc(v)}"`).join(' ');
const btn = (act, label, d, cls = '') => `<button class="btn xs ${cls}" data-act="${act}" ${dattrs(d)}>${esc(label)}</button>`;
// Symbol-Knopf; mit text wird die Beschriftung neben dem Symbol gezeigt (Karten), sonst nur als Tooltip (Tabellen)
const ibtn = (act, icon, label, d, cls = '', text = '') =>
  `<button type="button" class="btn xs ${text ? '' : 'icon'} ${cls}" data-act="${act}" aria-label="${esc(label)}" ${text ? '' : `data-tip="${esc(label)}"`} ${dattrs(d)}>${ico(icon)}${text ? `<span>${esc(text)}</span>` : ''}</button>`;

function containerBtns(c, opts = {}) {
  if (!c) return '';
  const d = { id: c.id, name: c.name || '' }, F = !!opts.full;
  const b = (act, icon, label, cls = '', extra = {}) => ibtn(act, icon, label, { ...d, ...extra }, cls, F ? label : '');
  const links = (opts.webui ? webuiLink(c) : '') + (opts.logs !== false ? b('c:logs', 'logs', 'Logs') : '');
  let lim = '', run = '';
  if (S.snap?.actions_enabled && !c.self) {
    if (c.state === 'running') {
      // aktive Limits zeigen ihren Wert immer, damit man sie ohne Tooltip sieht
      lim += c.nano_cpus ? ibtn('c:unlimit', 'gauge', L(`CPU-Limit ${n1(c.nano_cpus / 1e9)} Kerne aufheben`, `Remove CPU limit of ${n1(c.nano_cpus / 1e9)} cores`), d, 'on', L(`${n1(c.nano_cpus / 1e9)} K`, `${n1(c.nano_cpus / 1e9)} c`))
        : b('c:limit', 'gauge', L('CPU begrenzen', 'Limit CPU'));
      lim += c.mem_limit_cfg > 0 ? ibtn('c:memunlimit', 'ram', L(`RAM-Limit ${fmtB(c.mem_limit_cfg)} aufheben`, `Remove RAM limit of ${fmtB(c.mem_limit_cfg)}`), d, 'on', fmtB(c.mem_limit_cfg, 0))
        : b('c:memlimit', 'ram', L('RAM begrenzen', 'Limit RAM'), '', { mem: c.mem || 0 });
      run += b('c:pause', 'pause', L('Pausieren', 'Pause')) + b('c:restart', 'restart', L('Neu starten', 'Restart')) + b('c:stop', 'stop', L('Stoppen', 'Stop'), 'danger');
    } else if (c.state === 'paused') run += b('c:unpause', 'play', L('Fortsetzen', 'Resume'), 'go');
    else run += b('c:start', 'play', L('Starten', 'Start'), 'go');
  }
  return [links, lim, run].filter(Boolean).map((x) => `<span class="bgrp">${x}</span>`).join('');
}
// Muss zur Liste PROTECTED in main.py passen: diese Dienste lassen sich nur drosseln, nicht beenden
const PROTECTED = new Set(['init', 'systemd', 'emhttpd', 'shfs', 'dockerd', 'containerd', 'nginx', 'php-fpm', 'sshd', 'unraidd',
  'mdrecoveryd', 'udevd', 'rsyslogd', 'libvirtd', 'smbd', 'nmbd', 'kthreadd', 'containerd-shim-runc-v2']);
function procBtns(p, { kill = true, full = false, who = '' } = {}) {
  if (!S.snap?.actions_enabled || !p || !p.pid || p.kthread || p.self) return '';
  const name = p.name || p.proc || '';
  const d = { pid: p.pid, ctime: p.ctime ?? '', name };
  const b = (act, icon, label, cls = '') => ibtn(act, icon, label, d, cls, full ? label : '');
  let h = p.nice >= 19 ? b('p:unthrottle', 'snail', L('Priorität wieder normal', 'Restore normal priority'), 'on') : b('p:throttle', 'snail', who ? L(`${who} drosseln`, `Throttle ${who}`) : L('Drosseln', 'Throttle'));
  if (!PROTECTED.has(name)) h += b('p:term', 'quit', who ? L(`${who} beenden`, `Quit ${who}`) : L('Beenden', 'Quit')) + (kill ? b('p:kill', 'kill', L('Hart beenden (Kill)', 'Force quit (kill)'), 'danger') : '');
  return `<span class="bgrp">${h}</span>`;
}
function webuiLink(c) {
  if (!c.webui || c.state !== 'running') return '';
  const url = c.webui.replace('[IP]', srvHost()).replace(/\[PORT:(\d+)\]/, '$1');
  if (!/^https?:\/\//.test(url)) return '';
  return `<a class="btn xs icon" href="${esc(url)}" target="_blank" rel="noopener" aria-label="${L('WebUI öffnen', 'Open WebUI')}" data-tip="${L('WebUI öffnen', 'Open WebUI')}">${ico('ext')}</a>`;
}
function insightHtml(i, idx) {
  const key = 'ins:' + i.title;
  const chips = [];
  if (i.group_name) chips.push(tag(i.group_name, 'acc'));
  if (i.cpu) chips.push(tag(L(`${n1(i.cpu)} % CPU · ${n1(i.cpu_cores)} Kerne`, `${n1(i.cpu)} % CPU · ${n1(i.cpu_cores)} cores`)));
  if (i.power_w) chips.push(tag(`≈ ${n1(i.power_w)} W`));
  let prog = '';
  if (i.progress != null) {
    prog = `<div class="prog">${bar(i.progress, 'accent')}<span class="num">${n1(i.progress)} %</span><b class="num">${i.eta_s ? L('noch ca. ' + fmtDur(i.eta_s), 'about ' + fmtDur(i.eta_s) + ' left') : L('Restzeit wird berechnet…', 'Calculating time left…')}</b></div>`;
  }
  let acts = '';
  if (i.container && !i.container.self) acts += containerBtns({ ...i.container, name: i.group_name }, { logs: true });
  if (i.pid && i.group_kind !== 'kernel' && !(i.container && i.container.self))
    acts += procBtns({ pid: i.pid, ctime: i.ctime, name: i.proc, nice: 0 }, { kill: false, full: true, who: i.proc });
  if (i.link) acts += `<button class="btn xs" data-go="${esc(i.link)}">Details ${ico('right')}</button>`;
  return `<div class="insight${i._stale ? ' stale' : ''}">${sevHtml(i.severity)}
    <div class="head"><b>${esc(i.title)}</b>${chips.join('')}</div>
    <div class="detail">${esc(i.detail)}</div>${prog}
    ${i.tip ? `<details data-key="${esc(key)}" ${S.open.has(key) ? 'open' : ''}><summary>${L('Was kann ich tun?', 'What can I do?')}</summary><p>${esc(i.tip)}</p></details>` : ''}
    ${acts ? `<div class="acts">${acts}</div>` : ''}</div>`;
}
document.addEventListener('toggle', (e) => {
  const k = e.target.dataset?.key; if (!k) return;
  if (e.target.open) S.open.add(k); else S.open.delete(k);
}, true);

const gscore = (g) => g.cpu + (g.read_bps + g.write_bps) / 4e7;
function groupTable(groups, { limit = 14, showActions = true } = {}) {
  if (!groups.length) return `<div class="empty">${L('Keine Daten', 'No data')}</div>`;
  const pw = groups.some((g) => g.power_w != null);
  let h = `<div class="tbl-wrap"><table><thead><tr><th>${L('Verbraucher', 'Consumer')}</th><th>CPU</th><th class="r">RAM</th><th class="r">${L('Lesen', 'Read')}</th><th class="r">${L('Schreiben', 'Write')}</th><th class="r">${L('Netz ↓/↑', 'Net ↓/↑')}</th>${pw ? `<th class="r">${L('Strom*', 'Power*')}</th>` : ''}<th>${L('Warum?', 'Why?')}</th>${showActions ? '<th></th>' : ''}</tr></thead><tbody>`;
  for (const g of groups.slice(0, limit)) {
    const open = S.open.has('g:' + g.key);
    const why = (g.explanations || []).map((e) => e.title).slice(0, 2).join(' · ');
    h += `<tr class="click${g._stale ? ' stale' : ''}" data-toggle="g:${esc(g.key)}">
      <td><div class="name"><span class="chev${open ? ' open' : ''}" aria-hidden="true">${ico('chevr')}</span>${avatar(g.name, g.icon, g.kind)}<span class="t"><b>${esc(g.name)}</b></span>${tag(KIND[g.kind] || g.kind)}${g.gpu ? tag('GPU', 'info') : ''}</div></td>
      <td><div class="cell-bar">${bar(g.cpu * 1.0, lvl(g.cpu, 15, 40))}<span class="num small" style="min-width:92px">${n1(g.cpu)} % · ${n1(g.cpu_cores)} ${L('K', 'c')}</span></div></td>
      <td class="r">${fmtB(g.mem)}</td><td class="r">${g.read_bps > 1024 ? fmtRate(g.read_bps) : '–'}</td><td class="r">${g.write_bps > 1024 ? fmtRate(g.write_bps) : '–'}</td>
      <td class="r small">${g.net_rx_bps != null ? fmtBits(g.net_rx_bps) + ' / ' + fmtBits(g.net_tx_bps) : '–'}</td>
      ${pw ? `<td class="r">${g.power_w != null ? '≈ ' + n1(g.power_w) + ' W' : '–'}</td>` : ''}
      <td class="small muted">${esc(why)}</td>
      ${showActions ? `<td><div class="btns">${g.container ? containerBtns({ ...g.container, name: g.name }, { logs: false }) : ''}</div></td>` : ''}</tr>`;
    if (open) {
      const ps = g.procs || [];
      h += ps.length ? ps.map((p) => `<tr class="sub"><td colspan="2"><div class="name">${picon(p.name)}<b>${esc(p.name)}</b><span class="mono muted small">${p.pid}</span></div><div class="cmd" title="${esc(p.cmd)}">${esc(p.cmd)}</div></td>
        <td class="r">${fmtB(p.mem)}</td><td class="r">${fmtRate(p.read_bps)}</td><td class="r">${fmtRate(p.write_bps)}</td>
        <td class="r small">${n1(p.cpu)} % ${L('(1 Kern = 100)', '(1 core = 100)')}</td>${pw ? '<td></td>' : ''}<td class="small">${p.eta && p.eta.progress != null ? `${esc(p.eta.file)} · ${n1(p.eta.progress)} %${p.eta.eta_s ? L(' · noch ' + fmtDur(p.eta.eta_s), ' · ' + fmtDur(p.eta.eta_s) + ' left') : ''}` : ''}</td>
        ${showActions ? `<td><div class="btns">${procBtns(p)}</div></td>` : ''}</tr>`).join('')
        : `<tr class="sub"><td colspan="9" class="muted">${L('Keine Prozessdetails (Zuordnung über Docker-Statistik).', 'No process details (assigned via Docker stats).')}</td></tr>`;
    }
  }
  h += '</tbody></table></div>';
  if (pw) h += `<div class="muted small" style="margin-top:6px">${L('* Strom geschätzt: zusätzlicher CPU-Paket-Verbrauch über der Grundlast, verteilt nach CPU-Anteil.', '* Estimated power: extra CPU package consumption above idle load, split by CPU share.')}</div>`;
  return h;
}

/* ------------------------------------------------------------------ Seiten */
const PAGES = {};

PAGES.overview = {
  title: L('Übersicht', 'Overview'),
  sub: L('Was dein Server gerade tut – und warum.', 'What your server is doing right now – and why.'),
  mount: () => `<div class="grid g12 mb" data-slot="tiles"></div>
    <div class="grid g12 mb">
      <div class="panel s4"><div class="panel-h">${L('Zustand', 'Health')} ${info(L('Gesundheits-Score aus Platten, Temperaturen, Parität und Containern. Wird alle 5 Minuten neu berechnet.', 'Health score based on disks, temperatures, parity and containers. Recalculated every 5 minutes.'))}<span class="right" data-slot="gtag"></span></div>
        <div data-slot="gauge"></div><div class="status-list" data-slot="status"></div></div>
      <div class="panel s8"><div class="panel-h">${L('Letzte 24 Stunden', 'Last 24 hours')} <span class="note" data-slot="hbnote"></span><span class="right">${seg('hbm', [['cpu', 'CPU'], ['mem', 'RAM'], ['pw', L('Strom', 'Power')]], S.hbMetric)}</span></div>
        <div data-slot="hb"><div class="empty">${L('lade Verlauf…', 'loading history…')}</div></div></div>
    </div>
    <div class="panel mb"><div class="panel-h">${L('Was passiert gerade – und warum?', "What's happening right now – and why?")} <span class="note" data-slot="inote"></span></div><div class="insights cols" data-slot="insights" data-hold data-grow></div></div>
    <div class="grid g12 mb">
      <div class="panel s5"><div class="panel-h">${L('Wer zieht gerade CPU?', "Who's using CPU right now?")} ${info(L('Anteile an der gesamten CPU-Leistung. Der graue Rest ist frei.', 'Shares of total CPU capacity. The gray remainder is free.'))}</div><div data-slot="donut"></div></div>
      <div class="panel s7"><div class="panel-h">${L('Last nach Tageszeit', 'Load by time of day')} ${info(L('Durchschnittliche CPU-Last der letzten 7 Tage – zeigt, wann Plex, Backups, Mover & Co. laufen.', 'Average CPU load over the last 7 days – shows when Plex, backups, the mover & co. run.'))}<span class="heat-legend" aria-hidden="true">${L('wenig', 'low')} ${[0, 1, 2, 3, 4].map((l) => `<i style="background:var(--heat-${l})"></i>`).join('')} ${L('viel', 'high')}</span></div>
        <div data-slot="heat"><div class="empty">${L('lade Verlauf…', 'loading history…')}</div></div><div class="muted small" data-slot="heatnote" style="margin-top:12px"></div></div>
    </div>
    <div class="panel mb"><div class="panel-h">Live <span class="note">${L('letzte 10 Minuten', 'last 10 minutes')}</span><span class="right">${seg('live', [['cpu', 'CPU'], ['mem', 'RAM'], ['pw', L('Strom', 'Power')], ['net', L('Netzwerk', 'Network')]], S.live)}</span></div>
      <canvas class="chart tall" id="ch-o-live"></canvas><div data-slot="livelegend"></div></div>
    <div class="panel"><div class="panel-h">${L('Wer verbraucht gerade was?', "Who's using what right now?")} <span class="note">${L('Zeile anklicken → Prozesse, Restzeit & Eingriffe', 'Click a row → processes, time left & actions')}</span>
      <span class="right">${seg('scope', [['all', L('Alle', 'All')], ['container', 'Docker'], ['vm', 'VMs'], ['system', 'System']], S.scope)}</span></div><div data-slot="consumers" data-hold data-grow></div></div>`,
  init() { this.loadHist(); S.timer = setInterval(() => this.loadHist(), 300000); },
  async loadHist() {
    try {
      const [d1, d7] = await Promise.all([api('/api/history?keys=cpu,mem,pkg_w,ups_w&range=86400'), api('/api/history?keys=cpu&range=604800')]);
      if (S.page !== 'overview') return;
      S.h24 = d1; this.drawHours();
      const acc = Array.from({ length: 4 }, () => Array.from({ length: 7 }, () => [0, 0]));
      for (const [ts, v] of d7.series.cpu || []) { const d = new Date(ts * 1000), c = (d.getDay() + 6) % 7, r = Math.floor(d.getHours() / 6); acc[r][c][0] += v; acc[r][c][1]++; }
      const grid = acc.map((row) => row.map(([sum, n]) => (n ? sum / n : null)));
      const best = heatmap($('#page [data-slot="heat"]'), grid, (v) => `Ø ${n0(v)} % CPU`);
      setSlot('heatnote', best ? L(`Am meisten los: <b>${DAYS[best.c]}, ${PARTS[best.r]}</b> mit Ø ${n0(best.v)} % CPU.`, `Busiest: <b>${DAYS[best.c]}, ${PARTS[best.r]}</b> with avg ${n0(best.v)} % CPU.`) : L('Noch keine Daten – füllt sich in den nächsten Tagen.', 'No data yet – fills up over the next few days.'));
    } catch (e) { console.error(e); }
  },
  drawHours() {
    const d = S.h24; if (!d) return;
    const pw = S.hbMetric === 'pw', mm = S.hbMetric === 'mem', ups = (d.series.ups_w || []).length > 0;
    const key = pw ? (ups ? 'ups_w' : 'pkg_w') : mm ? 'mem' : 'cpu';
    const h0 = Math.floor(now() / 3600) * 3600 - 23 * 3600;
    const hrs = Array.from({ length: 24 }, () => ({ s: 0, n: 0, mx: 0, c: 0, cn: 0 }));
    for (const [ts, v, mx] of d.series[key] || []) { const i = Math.floor((ts - h0) / 3600); if (i >= 0 && i < 24) { hrs[i].s += v; hrs[i].n++; hrs[i].mx = Math.max(hrs[i].mx, mx); } }
    for (const [ts, v] of d.series.cpu || []) { const i = Math.floor((ts - h0) / 3600); if (i >= 0 && i < 24) { hrs[i].c += v; hrs[i].cn++; } }
    const price = S.snap?.price_kwh || 0.3, unit = pw ? ' W' : ' %';
    const hh = (t) => new Date(t * 1000).toLocaleTimeString(LOC, { hour: '2-digit', minute: '2-digit' });
    const cols = hrs.map((h, i) => {
      const t = h0 + i * 3600, v = h.n ? h.s / h.n : null;
      const rows = v == null ? [[L('Daten', 'Data'), L('keine', 'none')]] : pw
        ? [[L('Ø Leistung', 'Avg power'), n0(v) + ' W'], [L('Spitze', 'Peak'), n0(h.mx) + ' W'], [L('Energie', 'Energy'), n1(v / 1000, 2) + ' kWh'], [L('Kosten', 'Cost'), money((v / 1000) * price)]]
        : [[mm ? L('Ø RAM', 'Avg RAM') : L('Ø CPU', 'Avg CPU'), n0(v) + ' %'], [L('Spitze', 'Peak'), n0(h.mx) + ' %']];
      return { v, label: i % 3 === 0 || i === 23 ? (i === 23 ? L('jetzt', 'now') : new Date(t * 1000).getHours().toString().padStart(2, '0')) : '',
        aria: `${hh(t)}: ${v == null ? L('keine Daten', 'no data') : n0(v) + unit}`,
        tip: `<p><span>${hh(t)} – ${hh(t + 3600)}</span>${i === 23 ? `<em class="tag" style="background:rgba(255,255,255,.2);color:inherit">${L('läuft', 'in progress')}</em>` : ''}</p><dl>${rows.map(([a, b]) => `<div><dt>${a}</dt><dd>${b}</dd></div>`).join('')}</dl>` };
    });
    const vals = cols.map((c) => c.v).filter((v) => v != null);
    const avg = vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : null;
    const max = pw ? niceMax(Math.max(10, ...vals) * 1.08) : Math.min(100, niceMax(Math.max(10, ...vals) * 1.08));
    hbars($('#page [data-slot="hb"]'), cols, { max, avg, avgLabel: `Ø ${n0(avg)}${unit}`, fmtAxis: (v) => n0(v) + (pw ? ' W' : ' %') });
    const tot = pw && vals.length ? vals.reduce((a, b) => a + b, 0) / 1000 : null;
    setSlot('hbnote', pw ? (tot != null ? `${n1(tot, 1)} kWh · ${money(tot * price)} in 24 h${ups ? '' : L(' (nur CPU)', ' (CPU only)')}` : '') : (avg != null ? (mm ? L(`Ø ${n0(avg)} % RAM belegt`, `avg ${n0(avg)} % RAM used`) : L(`Ø ${n0(avg)} % CPU-Last`, `avg ${n0(avg)} % CPU load`)) : ''));
  },
  update(s) {
    const cpu = s.cpu, mem = s.mem, sens = s.sensors, pw = s.power, inet = s.internet, sec = s.security || {}, b = S.buf;
    const t = sens.cpu_temp, crit = sens.cpu_crit || 100;
    const old = b.length > 40 ? b.slice(0, 15) : null, avgOld = (k) => (old ? old.reduce((a, x) => a + (x[k] || 0), 0) / old.length : null);
    const sample = (k, n) => { if (!b.length) return Array(n).fill(0); const st = Math.max(1, Math.floor(b.length / n)); const out = []; for (let i = n - 1; i >= 0; i--) { const sl = b.slice(Math.max(0, b.length - (i + 1) * st), b.length - i * st); out.push(sl.length ? sl.reduce((a, x) => a + (x[k] || 0), 0) / sl.length : 0); } return out; };
    const watts = pw.total_w ?? pw.est_total_w ?? pw.cpu_package, wkey = pw.total_w != null ? 'ups' : 'pkg';
    const wextra = pw.total_w == null && pw.est_total_w != null ? pw.extra_w || 0 : 0;
    const rxM = s.net.rx_bps * 8 / 1e6, big = rxM >= 1000;
    const vs = L('im Vergleich zu vor ~10 Minuten', 'compared to ~10 minutes ago');
    tiles('tiles', [
      { id: 'cpu', tone: 'sky', label: L('CPU-Auslastung', 'CPU usage'), tip: L(`Anteil der gesamten CPU (${cpu.threads} Threads). Temperatur: heißester Sensor.`, `Share of total CPU (${cpu.threads} threads). Temperature: hottest sensor.`), value: cpu.total, fmt: n0, unit: '%',
        sub: `${delta(old ? cpu.total - avgOld('cpu') : null, L(' Pkt', ' pts'), vs)}${t != null ? `<span>${n0(t)} °C</span>` : ''}${cpu.throttling ? `<span class="tag crit">${L('drosselt', 'throttling')}</span>` : ''}`,
        alarm: cpu.throttling || (t != null && t >= crit - 3), viz: { type: 'spark', values: sample('cpu', 8) }, more: L('Kerne & Temperatur', 'Cores & temperature'), go: 'cpu' },
      { id: 'mem', tone: 'mint', label: L('Arbeitsspeicher', 'Memory'), tip: L('Belegter RAM inkl. Docker. ZFS-ARC zählt als frei, weil er bei Bedarf schrumpft.', 'Used RAM incl. Docker. ZFS ARC counts as free because it shrinks when needed.'), value: mem.percent, fmt: n0, unit: '%',
        sub: `<span>${L(`${fmtB(mem.used)} von ${fmtB(mem.total)}`, `${fmtB(mem.used)} of ${fmtB(mem.total)}`)}</span>`, alarm: mem.percent >= 90, viz: { type: 'ring', value: mem.percent }, more: L('RAM & Verbraucher', 'Memory & consumers'), go: 'memory' },
      { id: 'pw', tone: 'lemon', label: L('Stromverbrauch', 'Power consumption'), tip: pw.total_w != null ? (pw.total_src === 'plug' ? L('Gesamtverbrauch laut Messsteckdose.', 'Total consumption according to the smart plug.') : L('Gesamtverbrauch laut USV.', 'Total consumption according to the UPS.')) : wextra ? L(`Geschätzt: Prozessor (gemessen) + ${n0(wextra)} W für Platten, Mainboard und Netzteil (Einstellungen → Strompreis).`, `Estimated: processor (measured) + ${n0(wextra)} W for disks, mainboard and power supply (Settings → Electricity price).`) : L('Nur der Prozessor (Intel RAPL). Gesamtverbrauch gibt es mit einer USV, oder trag unter Einstellungen → Strompreis den restlichen Verbrauch ein.', 'Processor only (Intel RAPL). For total consumption, connect a UPS or enter the remaining consumption under Settings → Electricity price.'), value: watts, fmt: n0, unit: ' W',
        sub: `${delta(old && watts != null ? watts - avgOld(wkey) : null, ' W', vs)}<span>${watts != null ? money((watts * 24) / 1000 * (s.price_kwh || 0.3)) + L('/Tag', '/day') : L('keine Messung', 'no reading')}</span>`,
        viz: { type: 'bars', values: sample(wkey, 5).map((v) => v + wextra) }, more: L('Strom & Kosten', 'Power & costs'), go: 'power' },
      { id: 'net', tone: 'coral', label: L('Netzwerk ↓', 'Network ↓'), tip: L('Empfangen über alle echten Netzwerkkarten. Darunter: gesendet.', 'Received across all physical network cards. Below: sent.'), value: big ? rxM / 1000 : rxM, fmt: big ? (v) => n1(v, 2) : (v) => (v < 10 ? n1(v) : n0(v)), unit: big ? ' Gbit/s' : ' Mbit/s',
        sub: `<span>↑ ${fmtBits(s.net.tx_bps)}</span>`, viz: { type: 'eq', values: [...Array(Math.max(0, 10 - b.length)).fill(0), ...b.slice(-10).map((x) => x.rx || 0)] }, more: L('Netzwerk & Internet', 'Network & internet'), go: 'network' },
    ]);

    gauge($('#page [data-slot="gauge"]'), sec.health_score, 'ov');
    setSlot('gtag', scoreTag(sec.health_score));
    const ur = s.disks.unraid, p = ur?.parity, off = inet.online === false;
    const nc = (sec.findings || []).filter((f) => f.severity === 'crit' && f.category === 'security').length, nw = (sec.findings || []).filter((f) => f.severity === 'warn' && f.category === 'security').length;
    const row = (go, icon, cls, name, small, em) => `<a href="#${go}"><span class="ic ${cls}">${ico(icon)}</span><span>${name}<small>${small}</small></span><em>${em}</em></a>`;
    setSlot('status', [
      row('cpu', 'temp', cpu.throttling || (t != null && t >= crit - 3) ? 'crit' : t >= 85 ? 'warn' : 'ok', L('CPU-Temperatur', 'CPU temperature'), cpu.throttling ? L('drosselt gerade – Leistung geht verloren', 'throttling right now – losing performance') : t != null ? L(`Grenze ${n0(crit)} °C`, `limit ${n0(crit)} °C`) : L('kein Sensor', 'no sensor'), t != null ? `${n0(t)} °C` : '–'),
      row('network', 'globe', off ? 'crit' : inet.online ? 'ok' : '', 'Internet', off ? L('nicht erreichbar', 'unreachable') : inet.online ? L(`online · ${n1(inet.loss_pct ?? 0)} % Verlust`, `online · ${n1(inet.loss_pct ?? 0)} % loss`) : L('wird geprüft', 'checking'), inet.latency_ms != null ? `${n0(inet.latency_ms)} ms` : '–'),
      ur?.kind === 'linux' ? (() => { const v = (ur.volumes || []).filter((x) => !x.network && x.size).map((x) => ({ ...x, pct: (x.used / x.size) * 100 })).sort((a, b) => b.pct - a.pct)[0];
        return v ? row('storage', 'storage', v.pct >= 92 ? 'crit' : v.pct >= 80 ? 'warn' : 'ok', L('Speicher', 'Storage'), L(`am vollsten: ${esc(v.name)}`, `fullest: ${esc(v.name)}`), `${n0(v.pct)} %`) : ''; })()
      : ur ? (p.active ? row('storage', 'storage', 'warn', esc(p.label), p.eta_s ? L(`noch ca. ${fmtDur(p.eta_s)}`, `about ${fmtDur(p.eta_s)} left`) : L('läuft', 'running'), `${n0(p.pct)} %`)
        : row('storage', 'storage', ur.num_disabled || ur.num_missing ? 'crit' : 'ok', 'Array', ur.array_state === 'STARTED' ? L('gestartet', 'started') : esc(ur.array_state || ''), ur.num_disabled || ur.num_missing ? L('Problem', 'Problem') : 'OK')) : '',
      row('security', 'security', nc ? 'crit' : nw ? 'warn' : 'ok', L('Sicherheit', 'Security'), L(`${nc} kritisch · ${nw} Warnungen`, `${nc} critical · ${nw} ${nw === 1 ? 'warning' : 'warnings'}`), sec.score != null ? `${sec.score}/100` : '…'),
    ].join(''));

    const SEVO = { crit: 3, warn: 2, info: 1, ok: 0 };
    const insl = sticky('ins', s.insights || [], (i) => i.group || i.title.replace(/[\d.,]+/g, '#'), (i) => (SEVO[i.severity] ?? 1) * 1000 + (i.cpu || 0), { linger: 0 });
    setSlot('insights', insl.map(insightHtml).join('') || `<div class="empty">${L('Alles ruhig – nichts Auffälliges.', 'All quiet – nothing unusual.')}</div>`);
    const ins = s.insights || [], ic = ins.filter((i) => i.severity === 'crit').length;
    setSlot('inote', ins.length ? L(`${ins.length} Erklärungen${ic ? ` · ${ic} kritisch` : ''}`, `${ins.length} ${ins.length === 1 ? 'explanation' : 'explanations'}${ic ? ` · ${ic} critical` : ''}`) : '');

    const gs = s.groups.filter((g) => g.cpu > 0).sort((a, c) => c.cpu - a.cpu), top = gs.slice(0, 4);
    const rest = Math.max(0, cpu.total - top.reduce((a, g) => a + g.cpu, 0));
    donut($('#page [data-slot="donut"]'), [...top.map((g, i) => ({ label: g.name, v: g.cpu, color: PAL[i] })), { label: L('Sonstige', 'Other'), v: rest, color: PAL[4] }], cpu.total, L('CPU gesamt', 'CPU total'));

    // lokale Variable heißt LV (nicht L), damit sie die Übersetzungsfunktion L() nicht verdeckt
    const LV = S.live;
    const live = chart('ch-o-live', LV === 'cpu' || LV === 'mem' ? { max: 100, span: 600, fmt: (v) => n0(v) } : LV === 'pw' ? { span: 600, fmt: (v) => n0(v) + ' W' } : { span: 600, fmt: (v) => fmtBits(v).replace('/s', '') });
    const ser = LV === 'cpu' ? [{ label: 'CPU %', color: COL.cpu, data: b.map((x) => [x.t, x.cpu]), fill: true }, { label: L('IO-Wait %', 'I/O wait %'), color: COL.io, data: b.map((x) => [x.t, x.iowait]) }, { label: 'Temp °C', color: COL.temp, data: b.map((x) => [x.t, x.temp]) }]
      : LV === 'mem' ? [{ label: 'RAM %', color: COL.mem, data: b.map((x) => [x.t, x.mem]), fill: true }, { label: 'Swap %', color: COL.temp, data: b.map((x) => [x.t, x.swap]) }]
      : LV === 'pw' ? [{ label: L('CPU-Paket', 'CPU package'), color: COL.pkg, data: b.map((x) => [x.t, x.pkg]), fill: true }, { label: L('Gesamt (USV)', 'Total (UPS)'), color: COL.ups, data: b.map((x) => [x.t, x.ups]) }]
        : [{ label: L('Empfangen', 'Received'), color: COL.rx, data: b.map((x) => [x.t, x.rx]), fill: true }, { label: L('Gesendet', 'Sent'), color: COL.tx, data: b.map((x) => [x.t, x.tx]) }];
    live?.set(ser);
    setSlot('livelegend', legend(ser.filter((x) => x.data.some((p) => p[1] != null)).map((x) => [x.label, x.color])));

    const sc = S.scope, kinds = { container: ['container'], vm: ['vm'], system: ['system', 'kernel', 'host'] }[sc];
    setSlot('consumers', groupTable(sticky('cons:' + sc, s.groups.filter((g) => (kinds ? kinds.includes(g.kind) : true) && (g.cpu >= 0.05 || g.read_bps + g.write_bps > 1e5 || (kinds && g.kind !== 'kernel'))), (g) => g.key, gscore)));
  },
};

PAGES.cpu = {
  title: L('CPU & Temperatur', 'CPU & temperature'),
  sub: L('Jeder Kern, sein Takt und wie heiß er ist.', 'Every core, its clock speed and how hot it runs.'),
  mount: () => `<div class="panel mb" data-slot="head"></div>
    <div class="grid g2 mb"><div class="panel"><h2>${L('Kerne', 'Cores')}</h2><div class="cores" data-slot="cores"></div></div>
      <div class="panel"><h2>${L('Verlauf (10 min)', 'History (10 min)')}</h2><canvas class="chart tall" id="ch-c-cpu"></canvas>${legend([['CPU %', COL.cpu], [L('IO-Wait %', 'I/O wait %'), COL.io], ['Temp °C', COL.temp]])}
      <canvas class="chart" id="ch-c-pw" style="margin-top:12px"></canvas>${legend([[L('CPU-Paket W', 'CPU package W'), COL.pkg]])}</div></div>
    <div class="panel"><h2>${L('CPU-Verbraucher', 'CPU consumers')}</h2><div data-slot="top" data-hold data-grow></div></div>`,
  update(s) {
    const c = s.cpu, t = s.sensors.cpu_temp, crit = s.sensors.cpu_crit || 100;
    setSlot('head', `<div class="panel-h">${esc(s.host.cpu_model || 'CPU')}</div><div class="stat-row">
      <div class="stat"><div class="l">${L('Auslastung', 'Usage')}</div><div class="v ${c.total >= 90 ? 'crit' : c.total >= 70 ? 'warn' : ''}">${n1(c.total)} %</div></div>
      <div class="stat"><div class="l">${L('Temperatur', 'Temperature')}</div><div class="v ${t >= crit - 3 ? 'crit' : t >= 85 ? 'warn' : ''}">${t != null ? n0(t) + ' °C' : '–'}</div></div>
      <div class="stat"><div class="l">${L('Takt Ø / max', 'Clock avg / max')}</div><div class="v">${n0(c.mhz_avg)} / ${n0(c.mhz_max)} MHz</div></div>
      <div class="stat"><div class="l">${L('CPU-Paket', 'CPU package')}</div><div class="v">${s.power.cpu_package != null ? n1(s.power.cpu_package) + ' W' : '–'}</div></div>
      <div class="stat"><div class="l">${L('Benutzer / System', 'User / system')}</div><div class="v">${n1(c.user)} / ${n1(c.system)} %</div></div>
      <div class="stat"><div class="l">${L('IO-Wait', 'I/O wait')}</div><div class="v ${c.iowait >= 20 ? 'warn' : ''}">${n1(c.iowait)} %</div></div>
      <div class="stat"><div class="l">Load 1/5/15</div><div class="v">${c.load ? c.load.map((x) => n1(x)).join(' / ') : '–'}</div></div>
      <div class="stat"><div class="l">${L('Kerne / Threads', 'Cores / threads')}</div><div class="v">${c.cores_phys} / ${c.threads}</div></div>
      <div class="stat"><div class="l">${L('Thermische Drosselung', 'Thermal throttling')}</div><div class="v ${c.throttling ? 'crit' : c.throttle_total ? 'warn' : 'ok'}">${c.throttling ? L('JETZT', 'NOW') : c.throttle_total ? n0(c.throttle_total) + '×' : L('keine', 'none')}</div></div>
      </div>${c.throttling || (t && t >= crit - 3) ? `<div class="insight">${sevHtml('crit')}<div class="head"><b>${L(`Die CPU erreicht ${n0(t)} °C und drosselt sich.`, `The CPU is reaching ${n0(t)} °C and throttling itself.`)}</b></div><div class="detail">${L(`Bei ${n0(crit)} °C (TjMax) senkt die CPU den Takt. Dauerhaft so heiß ist nicht schädlich, kostet aber Leistung und Strom. Häufige Ursachen: unbegrenzte Power-Limits im BIOS (beim i9-12900K oft 241 W), schwacher Kühler oder Dauerlast durch Transcoding/Konvertierung.`, `At ${n0(crit)} °C (TjMax) the CPU lowers its clock speed. Running this hot all the time isn't harmful, but it costs performance and power. Common causes: unlimited power limits in the BIOS (often 241 W on the i9-12900K), a weak cooler or sustained load from transcoding/conversion.`)}</div></div>` : ''}`);
    setSlot('cores', c.cores.map((k) => {
      const ty = k.type ? L(`${k.type}-Core`, `${k.type}-core`) : L('Kern', 'Core');
      const meta = `<div class="meta">${k.temp != null ? `<span class="${tcls(k.temp, 80, crit - 3)}">${n0(k.temp)} °C</span>` : ''} ${k.cpus[0].mhz ? '· ' + n1(k.cpus[0].mhz / 1000, 2) + ' GHz' : ''}</div>`;
      if (k.cpus.length >= 2) {
        const [a, b2] = k.cpus;
        return `<div class="core-row"><div class="lbl">CPU ${a.n} (${ty}) - HT ${b2.n}</div>${pct(a.pct)}${bar(a.pct)}${pct(b2.pct)}${bar(b2.pct)}${meta}</div>`;
      }
      const a = k.cpus[0];
      return `<div class="core-row single"><div class="lbl">CPU ${a.n} (${ty})</div>${pct(a.pct)}${bar(a.pct)}${meta}</div>`;
    }).join(''));
    const b = S.buf;
    chart('ch-c-cpu', { max: 100, span: 600 })?.set([{ label: 'CPU %', color: COL.cpu, data: b.map((x) => [x.t, x.cpu]), fill: true },
      { label: L('IO-Wait %', 'I/O wait %'), color: COL.io, data: b.map((x) => [x.t, x.iowait]) }, { label: 'Temp °C', color: COL.temp, data: b.map((x) => [x.t, x.temp]) }]);
    chart('ch-c-pw', { span: 600, fmt: (v) => n0(v) + ' W' })?.set([{ label: L('CPU-Paket', 'CPU package'), color: COL.pkg, data: b.map((x) => [x.t, x.pkg]), fill: true }]);
    setSlot('top', groupTable(sticky('cpu', s.groups.filter((g) => g.cpu >= 0.05), (g) => g.key, gscore), { limit: 20 }));
  },
};

PAGES.memory = {
  title: L('Arbeitsspeicher', 'Memory'),
  sub: L('Wie voll der RAM ist, wer ihn belegt und wann es eng wird.', 'How full your RAM is, who is using it and when it gets tight.'),
  mount: () => `<div class="panel mb" data-slot="head"></div>
    <div class="grid g12 mb">
      <div class="panel s5"><div class="panel-h">${L('Wer belegt den RAM?', 'Who is using RAM?')} ${info(L('Anteile am gesamten RAM. Der graue Rest ist frei oder Datei-Cache, den Linux bei Bedarf sofort freigibt.', 'Shares of total RAM. The gray remainder is free or file cache, which Linux releases immediately when needed.'))}</div><div data-slot="donut"></div></div>
      <div class="panel s7"><div class="panel-h">${L('Letzte 24 Stunden', 'Last 24 hours')} <span class="note" data-slot="hbnote"></span></div>
        <div data-slot="hb"><div class="empty">${L('lade Verlauf…', 'loading history…')}</div></div></div>
    </div>
    <div class="panel mb"><h2>${L('Verlauf (10 min)', 'History (10 min)')}</h2><canvas class="chart tall" id="ch-m-mem"></canvas><div data-slot="mlegend"></div></div>
    <div class="panel"><h2>${L('RAM-Verbraucher', 'Memory consumers')}</h2><div data-slot="top" data-hold data-grow></div></div>`,
  init() { this.loadHist(); S.timer = setInterval(() => this.loadHist(), 300000); },
  async loadHist() {
    try {
      const d = await api('/api/history?keys=mem&range=86400');
      if (S.page !== 'memory') return;
      this.h = d; this.drawHours();
      if (S.snap) this.update(S.snap);
    } catch (e) { console.error(e); }
  },
  peak() {
    let best = null;
    for (const [ts, , mx] of this.h?.series.mem || []) if (!best || mx > best[1]) best = [ts, mx];
    return best;
  },
  drawHours() {
    const ser = this.h?.series.mem || [];
    const h0 = Math.floor(now() / 3600) * 3600 - 23 * 3600;
    const hrs = Array.from({ length: 24 }, () => ({ s: 0, n: 0, mx: 0 }));
    for (const [ts, v, mx] of ser) { const i = Math.floor((ts - h0) / 3600); if (i >= 0 && i < 24) { hrs[i].s += v; hrs[i].n++; hrs[i].mx = Math.max(hrs[i].mx, mx); } }
    const hh = (t) => new Date(t * 1000).toLocaleTimeString(LOC, { hour: '2-digit', minute: '2-digit' });
    const cols = hrs.map((h, i) => {
      const t = h0 + i * 3600, v = h.n ? h.s / h.n : null;
      const rows = v == null ? [[L('Daten', 'Data'), L('keine', 'none')]] : [[L('Ø RAM', 'Avg RAM'), n0(v) + ' %'], [L('Spitze', 'Peak'), n0(h.mx) + ' %']];
      return { v, label: i % 3 === 0 || i === 23 ? (i === 23 ? L('jetzt', 'now') : new Date(t * 1000).getHours().toString().padStart(2, '0')) : '',
        aria: `${hh(t)}: ${v == null ? L('keine Daten', 'no data') : n0(v) + ' %'}`,
        tip: `<p><span>${hh(t)} – ${hh(t + 3600)}</span></p><dl>${rows.map(([a, b]) => `<div><dt>${a}</dt><dd>${b}</dd></div>`).join('')}</dl>` };
    });
    const vals = cols.map((c) => c.v).filter((v) => v != null);
    const avg = vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : null;
    hbars($('#page [data-slot="hb"]'), cols, { max: Math.min(100, niceMax(Math.max(10, ...vals) * 1.08)), avg, avgLabel: `Ø ${n0(avg)} %`, fmtAxis: (v) => n0(v) + ' %' });
    const pk = this.peak();
    setSlot('hbnote', pk ? L(`Spitze ${n0(pk[1])} % um ${hh(pk[0])}`, `peak ${n0(pk[1])} % at ${hh(pk[0])}`) : '');
  },
  update(s) {
    const m = s.mem, arc = m.zfs_arc || 0, apps = Math.max(0, m.used - arc);
    const sumK = (k) => s.groups.filter((g) => g.kind === k).reduce((a, g) => a + (g.mem || 0), 0);
    const dock = sumK('container'), vms = sumK('vm'), pk = this.peak();
    const st = (l, v, cls = '') => `<div class="stat"><div class="l">${l}</div><div class="v ${cls}">${v}</div></div>`;
    setSlot('head', `<div class="panel-h">${L(`${fmtB(m.total)} Arbeitsspeicher`, `${fmtB(m.total)} of memory`)}</div><div class="stat-row">
      ${st(L('Belegt', 'Used'), n1(m.percent) + ' %', m.percent >= 90 ? 'crit' : m.percent >= 80 ? 'warn' : '')}
      ${st(L('Belegt / gesamt', 'Used / total'), `${fmtB(m.used)} / ${fmtB(m.total)}`)}
      ${st(L('Verfügbar', 'Available'), fmtB(m.available))}
      ${st(L('Datei-Cache', 'File cache'), fmtB(m.cached))}
      ${m.zfs_arc != null ? st(L('ZFS-Cache (ARC)', 'ZFS cache (ARC)'), fmtB(arc)) : ''}
      ${st(L('Gemeinsam / tmpfs', 'Shared / tmpfs'), fmtB(m.shmem || 0))}
      ${dock ? st('Docker', fmtB(dock)) : ''}
      ${vms ? st('VMs', fmtB(vms)) : ''}
      ${st('Swap', m.swap_total ? `${fmtB(m.swap_used)} / ${fmtB(m.swap_total)}` : L('keiner', 'none'), m.swap_percent > 50 ? 'warn' : '')}
      ${st(L('Spitze 24 h', 'Peak 24 h'), pk ? `${n0(pk[1])} %` : '–', pk && pk[1] >= 90 ? 'warn' : '')}
      </div>${m.percent >= 90 ? `<div class="insight">${sevHtml('crit')}<div class="head"><b>${L(`Der RAM ist zu ${n0(m.percent)} % belegt.`, `RAM is ${n0(m.percent)} % full.`)}</b></div><div class="detail">${L('Wird es noch enger, lagert Linux auf Swap aus oder beendet Prozesse (OOM-Killer). Unten siehst du, wer am meisten belegt. Bei Containern hilft ein Speicherlimit.', 'If it gets any tighter, Linux swaps out or kills processes (OOM killer). Below you can see who is using the most. For containers, a memory limit helps.')}</div></div>` : ''}`);
    const pct = (b) => (b / m.total) * 100;
    const gs = s.groups.filter((g) => g.mem > 0).sort((a, c) => c.mem - a.mem).slice(0, 4);
    let top = gs.map((g, i) => ({ label: g.name, v: pct(g.mem), color: PAL[i] }));
    const appsP = pct(apps), topSum = top.reduce((a, p) => a + p.v, 0);
    if (topSum > appsP && topSum > 0) top = top.map((p) => ({ ...p, v: (p.v * appsP) / topSum }));
    const parts = [...top, { label: L('Sonstige Programme', 'Other programs'), v: Math.max(0, appsP - top.reduce((a, p) => a + p.v, 0)), color: 'var(--c5)' }];
    if (arc) parts.push({ label: L('ZFS-Cache', 'ZFS cache'), v: pct(arc), color: 'var(--c2)' });
    donut($('#page [data-slot="donut"]'), parts, m.percent, L('belegt', 'used'));
    const b = S.buf, sw = b.some((x) => x.swap != null);
    const ser = [{ label: 'RAM %', color: COL.mem, data: b.map((x) => [x.t, x.mem]), fill: true }, ...(sw ? [{ label: 'Swap %', color: COL.temp, data: b.map((x) => [x.t, x.swap]) }] : [])];
    chart('ch-m-mem', { max: 100, span: 600, fmt: (v) => n0(v) })?.set(ser);
    setSlot('mlegend', legend(ser.map((x) => [x.label, x.color])));
    setSlot('top', groupTable(sticky('mem', s.groups.filter((g) => g.mem >= 50 * 2 ** 20), (g) => g.key, (g) => g.mem / 1e8), { limit: 20 }));
  },
};

PAGES.services = {
  title: L('Dienste & Docker', 'Services & Docker'),
  sub: L('Container, VMs und Dienste des Servers – mit Eingriffsmöglichkeit.', "The server's containers, VMs and services – with controls."),
  mount: () => `<div class="panel mb"><div class="panel-h">${L('Docker-Container', 'Docker containers')} <span class="right muted small" data-slot="csum"></span></div><div data-slot="containers" data-hold></div></div>
    <div class="grid g2"><div class="panel"><h2>${L('Virtuelle Maschinen', 'Virtual machines')}</h2><div data-slot="vms" data-hold data-grow></div></div>
    <div class="panel"><h2>${L('System-Dienste, Kernel & Host-Prozesse', 'System services, kernel & host processes')}</h2><div data-slot="sys" data-hold data-grow></div></div></div>`,
  update(s) {
    const cs = s.containers || [];
    if (s.docker_error) { setSlot('containers', `<div class="empty">${esc(s.docker_error)}</div>`); }
    else {
      const thr = s.cpu.threads || 1, now_ = now();
      let h = `<div class="tbl-wrap"><table><thead><tr><th></th><th>Container</th><th>CPU</th><th class="r">RAM</th><th class="r">${L('Netz ↓ / ↑', 'Net ↓ / ↑')}</th><th class="r">${L('Disk L / S', 'Disk R / W')}</th><th class="r">${L('Läuft seit', 'Uptime')}</th><th>${L('Hinweise', 'Notes')}</th><th>${L('Aktionen', 'Actions')}</th></tr></thead><tbody>`;
      for (const c of sticky('ctr', cs, (x) => x.id, (x) => (x.state === 'running' ? 1e4 : 0) + x.cpu, { linger: 0 })) {
        const run = c.state === 'running';
        const hints = [];
        if (c.health) hints.push(tag(c.health, c.health === 'healthy' ? 'ok' : c.health === 'unhealthy' ? 'crit' : 'warn'));
        if (c.nano_cpus) hints.push(tag(L(`max ${n1(c.nano_cpus / 1e9)} Kerne`, `max ${n1(c.nano_cpus / 1e9)} cores`), 'acc'));
        if (c.cpuset) hints.push(tag(`Pinning ${c.cpuset}`));
        if (c.privileged) hints.push(tag('privileged', 'warn'));
        if (c.docker_sock && !c.self) hints.push(tag('docker.sock', 'warn'));
        if (c.network_mode === 'host') hints.push(tag(L('Host-Netz', 'host network')));
        if (c.devices?.some((d) => d && (d.includes('dri') || d.includes('nvidia')))) hints.push(tag('GPU', 'info'));
        if (c.restart_count >= 3) hints.push(tag(L(`${c.restart_count} Neustarts`, `${c.restart_count} restarts`), 'warn'));
        if (c.oom_killed) hints.push(tag('OOM', 'crit'));
        if (c.image_created && now_ - c.image_created > 365 * 86400) hints.push(tag(L(`Image ${Math.round((now_ - c.image_created) / 86400)} T alt`, `image ${Math.round((now_ - c.image_created) / 86400)} d old`), 'warn'));
        if (c.update === 'update') hints.push(onUnraid() ? `<a class="tag acc" href="${unraidDocker()}" target="_blank" rel="noopener" data-tip="${L('In Unraid unter Docker → Apply Update', 'In Unraid under Docker → Apply Update')}">${L('Update verfügbar', 'Update available')}</a>`
          : `<span class="tag acc" data-tip="${L('Neues Image holen', 'Pull the new image')}: docker compose pull &amp;&amp; docker compose up -d">${L('Update verfügbar', 'Update available')}</span>`);
        if (c.self) hints.push(tag(L('dieses Tool', 'this tool'), 'info'));
        const memPct = c.mem_limit ? (c.mem / c.mem_limit) * 100 : 0;
        h += `<tr><td><span class="dot ${esc(c.state)}" title="${esc(c.status)}"></span></td>
          <td><div class="name">${avatar(c.name, c.icon)}<div style="min-width:0"><b>${esc(c.name)}</b><div class="muted small t">${esc(c.image)}</div></div></div></td>
          <td>${run ? `<div class="cell-bar">${bar(c.cpu, lvl(c.cpu, 15, 40))}<span class="num small" style="min-width:90px">${n1(c.cpu)} % · ${n1((c.cpu * thr) / 100)} ${L('K', 'C')}</span></div>` : `<span class="muted">${esc(c.status)}</span>`}</td>
          <td class="r">${run ? fmtB(c.mem) + (c.mem_limit_cfg ? ` <span class="muted small">/ ${fmtB(c.mem_limit_cfg)}</span>` : '') : '–'}${memPct > 80 && c.mem_limit_cfg ? ' ⚠️' : ''}</td>
          <td class="r small">${run && c.network_mode !== 'host' ? fmtBits(c.net_rx_bps) + ' / ' + fmtBits(c.net_tx_bps) : run ? `<span class="muted">${L('Host-Netz', 'host network')}</span>` : '–'}</td>
          <td class="r small">${run ? fmtRate(c.blk_r_bps) + ' / ' + fmtRate(c.blk_w_bps) : '–'}</td>
          <td class="r small">${run && c.started_at ? fmtDur(now_ - c.started_at) : '–'}</td>
          <td>${hints.join(' ')}</td><td><div class="btns">${containerBtns(c, { webui: true })}</div></td></tr>`;
      }
      h += '</tbody></table></div>';
      setSlot('containers', cs.length ? h : `<div class="empty">${L('Keine Container gefunden', 'No containers found')}</div>`);
      const r = cs.filter((c) => c.state === 'running').length;
      const nu = cs.filter((c) => c.update === 'update').length, uc = s.updates || {};
      setSlot('csum', `${L(`${r} laufen · ${cs.length - r} gestoppt`, `${r} running · ${cs.length - r} stopped`)} · ${nu ? `<a href="${unraidDocker()}" target="_blank" rel="noopener"><b>${nu} Update${nu > 1 ? 's' : ''}</b></a> · ` : ''}<span data-tip="${uc.checked_ts ? L('Updates zuletzt geprüft ', 'Updates last checked ') + esc(ago(uc.checked_ts)) : L('Updates noch nicht geprüft', 'Updates not checked yet')}">${uc.running ? L('prüfe Updates…', 'checking for updates…') : `<button class="linkbtn" data-act="upd:check">${L('Updates prüfen', 'Check for updates')}</button>`}</span> · ${L('CPU in % der gesamten CPU (K = Kerne)', 'CPU as % of total CPU (C = cores)')}`);
    }
    // 'Keine Daten' kommt aus groupTable() (Teil 2) – muss dort identisch übersetzt sein
    setSlot('vms', groupTable(sticky('vms', s.groups.filter((g) => g.kind === 'vm'), (g) => g.key, gscore), { limit: 20 }).replace(L('Keine Daten', 'No data'), L('Keine laufenden VMs', 'No running VMs')));
    setSlot('sys', groupTable(sticky('sys', s.groups.filter((g) => ['system', 'kernel', 'host'].includes(g.kind) && (g.cpu >= 0.05 || g.read_bps + g.write_bps > 1e5)), (g) => g.key, gscore), { limit: 25 }));
  },
};

PAGES.processes = {
  title: L('Prozesse', 'Processes'),
  sub: L('Alles, was gerade läuft. 100 % CPU = ein voller Kern.', 'Everything running right now. 100 % CPU = one full core.'),
  mount: () => `<div class="panel"><div class="panel-h">${L('Prozesse', 'Processes')} <span class="right"><input type="text" id="proc-q" placeholder="${L('Suchen (Name, Befehl, Container)…', 'Search (name, command, container)…')}" value="${esc(S.procQ)}" style="width:280px">
    ${seg('psort', [['cpu', 'CPU'], ['mem', 'RAM'], ['io', 'Disk'], ['name', 'Name']], S.procSort)}
    <button class="btn small ${S.allProcs ? 'on' : ''}" id="proc-all">${S.allProcs ? L('Alle (live: Top 80)', 'All (live: top 80)') : L('Alle laden', 'Load all')}</button></span></div>
    <div class="muted small" style="margin-bottom:8px">${L('CPU: 100 % = ein voller Kern. „Drosseln“ setzt niedrigste CPU- und Festplatten-Priorität (der Prozess läuft weiter, bremst aber nichts mehr aus).', 'CPU: 100 % = one full core. “Throttle” sets the lowest CPU and disk priority (the process keeps running but no longer slows anything down).')}</div>
    <div data-slot="procs" data-hold data-grow></div></div>`,
  init() {
    $('#proc-q').addEventListener('input', (e) => { S.procQ = e.target.value; forceUpdate(); });
    $('#proc-all').addEventListener('click', async () => {
      if (S.allProcs) { S.allProcs = null; } else { S.allProcs = await api('/api/processes'); }
      render();
    });
  },
  update(s) {
    const q = S.procQ.toLowerCase();
    let ps = S.allProcs || s.procs;
    if (q) ps = ps.filter((p) => (p.name + ' ' + p.cmd + ' ' + (p.group_name || '')).toLowerCase().includes(q));
    const so = S.procSort;
    if (so === 'name') ps = [...ps].sort((a, b) => a.name.localeCompare(b.name, 'de') || a.pid - b.pid);
    else ps = sticky('proc:' + so + ':' + q, ps, (x) => x.pid, so === 'mem' ? (x) => x.mem : so === 'io' ? (x) => x.read_bps + x.write_bps : (x) => x.cpu + (x.read_bps + x.write_bps) / 5e6);
    const now_ = now();
    let h = `<div class="tbl-wrap"><table><thead><tr><th class="r">PID</th><th>${L('Prozess', 'Process')}</th><th>${L('Gehört zu', 'Belongs to')}</th><th class="r">CPU</th><th class="r">RAM</th><th class="r">${L('Lesen', 'Read')}</th><th class="r">${L('Schreiben', 'Write')}</th><th class="r">Nice</th><th class="r">${L('Läuft seit', 'Running for')}</th><th>${L('Fortschritt', 'Progress')}</th><th></th></tr></thead><tbody>`;
    for (const p of ps.slice(0, 300)) {
      const e = p.eta;
      h += `<tr class="${p._stale ? 'stale' : ''}"><td class="r mono">${p.pid}</td><td><div class="name">${picon(p.name)}<b>${esc(p.name)}</b></div><div class="cmd" title="${esc(p.cmd)}">${esc(p.cmd)}</div></td>
        <td class="small">${esc(p.group_name || '')}</td><td class="r"><span class="pct ${lvl(p.cpu, 50, 100)}" style="width:auto">${n1(p.cpu)} %</span></td>
        <td class="r">${fmtB(p.mem)}</td><td class="r small">${p.read_bps ? fmtRate(p.read_bps) : '–'}</td><td class="r small">${p.write_bps ? fmtRate(p.write_bps) : '–'}</td>
        <td class="r">${p.nice ?? ''}</td><td class="r small">${p.ctime ? fmtDur(now_ - p.ctime) : ''}</td>
        <td class="small">${e && e.progress != null ? `${n1(e.progress)} %${e.eta_s ? L(' · noch ' + fmtDur(e.eta_s), ' · ' + fmtDur(e.eta_s) + ' left') : ''}<div class="muted ell" title="${esc(e.file)}">${esc(e.file)}</div>` : e?.gpu ? tag(L('nutzt GPU', 'uses GPU'), 'info') : ''}</td>
        <td><div class="btns">${procBtns(p)}</div></td></tr>`;
    }
    h += '</tbody></table></div>';
    setSlot('procs', ps.length ? h + `<div class="muted small" style="margin-top:6px">${L(`${ps.length} von ${s.nprocs} Prozessen`, `${ps.length} of ${s.nprocs} processes`)}</div>` : `<div class="empty">${L('Nichts gefunden', 'Nothing found')}</div>`);
  },
};

PAGES.network = {
  title: L('Netzwerk & Internet', 'Network & internet'),
  sub: L('Schnittstellen, Verbindungen, offene Ports und die Leitung nach draußen.', 'Interfaces, connections, open ports and the line to the outside world.'),
  mount: () => `<div class="grid g2 mb"><div class="panel"><div class="panel-h">Internet <span class="right"><button class="btn small" data-act="net:speedtest">${L('Speedtest starten', 'Run speed test')}</button></span></div><div data-slot="inet"></div></div>
    <div class="panel"><h2>${L('Datenverkehr (10 min)', 'Traffic (10 min)')}</h2><canvas class="chart tall" id="ch-n-net"></canvas>${legend([[L('Empfangen', 'Received'), COL.rx], [L('Gesendet', 'Sent'), COL.tx]])}</div></div>
    <div class="panel mb hidden" id="modem-panel"><div class="panel-h">${L('Glasfaser-Modem', 'Fiber modem')} ${info(L('Werte, die das Modem auch auf seiner Login-Seite zeigt – NAS Pulse braucht dafür kein Passwort und ändert nichts.', 'Values the modem also shows on its login page – NAS Pulse needs no password for this and changes nothing.'))}<span class="right" data-slot="m-head"></span></div>
      <div class="grid g2"><div data-slot="m-body"></div>
      <div><h2 class="panel-h">${L('Empfangspegel (24 h)', 'Receive level (24 h)')}</h2><canvas class="chart" id="ch-m-rx"></canvas><div class="muted small">${L('Sinkt der Pegel langsam, ist oft ein Stecker verschmutzt oder die Faser geknickt.', 'If the level slowly drops, a connector is often dirty or the fiber is kinked.')}</div></div></div></div>
    <div class="panel mb"><h2>${L('Schnittstellen', 'Interfaces')}</h2><div data-slot="ifaces"></div></div>
    <div class="grid g2"><div class="panel"><h2>${L('Wer ist verbunden / was erzeugt Traffic?', "Who's connected / what's generating traffic?")}</h2><div data-slot="clients"></div></div>
    <div class="panel"><h2>${L('Offene Ports (lauschende Dienste)', 'Open ports (listening services)')}</h2><div data-slot="ports"></div></div></div>`,
  init() { S.mhist = null; this.loadModem(); S.timer = setInterval(() => this.loadModem(), 300000); },
  async loadModem() {
    if (!S.snap?.modem?.enabled || S.mload) return;
    S.mload = true;
    try {
      const d = await api('/api/history?keys=m_rx,m_temp&range=86400');
      if (S.page !== 'network') return;
      S.mhist = d; this.drawModem();
    } catch (e) { console.error(e); } finally { S.mload = false; }
  },
  drawModem() {
    const d = S.mhist; if (!d) return;
    chart('ch-m-rx', { span: 86400, min: -30, max: -5, fmt: (v) => n1(v, 0) + ' dBm' })?.set([{ label: L('Empfang', 'Receive'), color: COL.rx, data: (d.series.m_rx || []).map((r) => [r[0], r[1]]) }]);
  },
  modem(m) {
    const box = $('#modem-panel'); if (!box) return;
    box.classList.toggle('hidden', !m?.enabled);
    if (!m?.enabled) return;
    const q = m.rx_q, qt = { ok: ['ok', L('gut', 'good')], warn: ['warn', L('schwach', 'weak')], crit: ['crit', L('kritisch', 'critical')] }[q] || ['', '–'];
    const pos = m.rx_dbm == null ? null : Math.min(100, Math.max(0, ((m.rx_dbm + 30) / 25) * 100));
    setSlot('m-head', `<span class="muted small">${m.ok === false ? `<span class="t-crit">${esc(m.error || L('nicht erreichbar', 'unreachable'))}</span>` : `Firmware ${esc(m.fw || '–')}`}</span>${m.url ? ` <a class="btn small icon" href="${esc(m.url)}" target="_blank" rel="noopener" data-tip="${L('Modem öffnen', 'Open modem')}" aria-label="${L('Modem öffnen', 'Open modem')}">${ico('ext')}</a>` : ''}`);
    setSlot('m-body', `<div class="stat-row">
        <div class="stat"><div class="l">${L('Signal empfangen', 'Received signal')}</div><div class="v ${qt[0]}">${m.rx_dbm != null ? n1(m.rx_dbm, 1) + ' dBm' : '–'}</div><div class="muted small">${qt[1]}${q === 'ok' ? L(' (−8 bis −25 dBm)', ' (−8 to −25 dBm)') : ''}</div></div>
        <div class="stat"><div class="l">${L('Sendepegel', 'Transmit level')}</div><div class="v">${m.tx_dbm != null ? n1(m.tx_dbm, 1) + ' dBm' : '–'}</div></div>
        <div class="stat"><div class="l">${L('Modul-Temperatur', 'Module temperature')}</div><div class="v ${tcls(m.temp_c, 65, 70)}">${m.temp_c != null ? n0(m.temp_c) + ' °C' : '–'}</div></div></div>
        ${pos != null ? `<div class="rxscale" aria-hidden="true"><i style="left:${pos.toFixed(1)}%"></i></div><div class="rxlab muted small"><span style="left:0">−30</span><span style="left:20%">−25</span><span style="left:54%">${L('gut', 'good')}</span><span style="left:88%">−8</span><span style="right:0">−5 dBm</span></div>` : ''}
        <div class="kv" style="margin-top:12px"><div>${L('WAN-IPv4', 'WAN IPv4')}</div><div class="mono">${esc(m.wan_ip || '–')}</div><div>${L('IPv6-Präfix', 'IPv6 prefix')}</div><div class="mono">${esc(m.ipv6_prefix || '–')}</div><div>${L('Gegenstelle (OLT)', 'Remote end (OLT)')}</div><div>${esc(m.olt || '–')}</div></div>`);
    if (!S.mhist && !S.mload) this.loadModem();
  },
  update(s) {
    this.modem(s.modem);
    const i = s.internet, st = i.speedtest;
    setSlot('inet', `<div class="stat-row">
      <div class="stat"><div class="l">Status</div><div class="v ${i.online === false ? 'crit' : i.online ? 'ok' : ''}">${i.online === false ? 'OFFLINE' : i.online ? 'Online' : '…'}</div></div>
      <div class="stat"><div class="l">${L('Latenz', 'Latency')}</div><div class="v">${i.latency_ms != null ? n1(i.latency_ms) + ' ms' : '–'}</div></div>
      <div class="stat"><div class="l">${L('Paketverlust', 'Packet loss')}</div><div class="v ${(i.loss_pct || 0) > 2 ? 'warn' : ''}">${i.loss_pct != null ? n1(i.loss_pct) + ' %' : '–'}</div></div>
      <div class="stat"><div class="l">DNS</div><div class="v">${i.dns_ms != null ? n1(i.dns_ms) + ' ms' : '–'}</div></div>
      <div class="stat"><div class="l">Router</div><div class="v">${i.gateway ? (i.gateway.ms != null ? n1(i.gateway.ms) + ' ms' : L('keine Antwort', 'no response')) : '–'}</div></div></div>
      <div class="kv"><div>${L('Öffentliche IP', 'Public IP')}</div><div class="mono">${esc(i.public_ip || '–')}</div><div>Router</div><div class="mono">${esc(i.gateway?.ip || '–')}</div>
      ${(i.targets || []).map((t) => `<div>Ping ${esc(t.host)}</div><div>${t.ok ? n1(t.ms) + ' ms' : `<span class="t-crit">${L('keine Antwort', 'no response')}</span>`} <span class="muted small">(${L(`${t.loss_pct} % Verlust`, `${t.loss_pct} % loss`)})</span></div>`).join('')}
      <div>${L('Speedtest', 'Speed test')}</div><div>${st?.running ? L('läuft…', 'running…') : st?.error ? `<span class="t-crit">${esc(st.error)}</span>` : st ? `↓ <b>${n1(st.down_mbps)}</b> Mbit/s · ↑ <b>${n1(st.up_mbps)}</b> Mbit/s · ${n1(st.latency_ms)} ms <span class="muted small">(${ago(st.ts)})</span>` : `<span class="muted">${L('noch nicht ausgeführt', 'not run yet')}</span>`}</div>
      <div>${L('Ausfälle', 'Outages')}</div><div>${(i.outages || []).length ? i.outages.slice(0, 5).map((o) => `${fmtTime(o.start)} (${fmtDur(o.dur_s)})`).join('<br>') : `<span class="muted">${L('keine seit Start', 'none since startup')}</span>`}</div></div>`);
    const b = S.buf;
    chart('ch-n-net', { span: 600, fmt: (v) => fmtBits(v).replace('/s', '') })?.set([{ label: '↓', color: COL.rx, data: b.map((x) => [x.t, x.rx]), fill: true }, { label: '↑', color: COL.tx, data: b.map((x) => [x.t, x.tx]) }]);
    const ifs = s.net.ifaces.filter((x) => !x.virtual || x.rx_bps + x.tx_bps > 1e5);
    setSlot('ifaces', `<div class="tbl-wrap"><table><thead><tr><th>Name</th><th>IP</th><th class="r">${L('Leitung', 'Link')}</th><th class="r">${L('Empfangen', 'Received')}</th><th class="r">${L('Gesendet', 'Sent')}</th><th>${L('Auslastung', 'Utilization')}</th><th class="r">${L('Gesamt ↓ / ↑', 'Total ↓ / ↑')}</th><th class="r">${L('Fehler / Drops', 'Errors / drops')}</th></tr></thead><tbody>
      ${ifs.map((x) => `<tr><td><span class="dot ${x.up ? 'ok' : 'crit'}"></span> <b>${esc(x.name)}</b>${x.virtual ? ' ' + tag(L('virtuell', 'virtual')) : ''}</td><td class="mono">${esc(x.ips.join(', '))}</td>
        <td class="r">${x.speed_mbps ? (x.speed_mbps >= 1000 ? n1(x.speed_mbps / 1000) + ' Gbit' : x.speed_mbps + ' Mbit') : '–'}</td>
        <td class="r">${fmtBits(x.rx_bps)}</td><td class="r">${fmtBits(x.tx_bps)}</td>
        <td>${x.util_pct != null ? `<div class="cell-bar">${bar(x.util_pct)}<span class="num small">${n0(x.util_pct)} %</span></div>` : '<span class="muted small">–</span>'}</td>
        <td class="r small">${fmtD(x.rx_total)} / ${fmtD(x.tx_total)}</td><td class="r ${x.errors ? 't-warn' : ''}">${x.errors} / ${x.drops}</td></tr>`).join('')}</tbody></table></div>`);
    const cn = s.net.connections || {};
    const nets = s.groups.filter((g) => (g.net_rx_bps || 0) + (g.net_tx_bps || 0) > 2000).sort((a, b2) => b2.net_rx_bps + b2.net_tx_bps - a.net_rx_bps - a.net_tx_bps);
    const none = `<span class="muted">${L('keine', 'none')}</span>`;
    setSlot('clients', `<div class="kv mb">
      <div>${L('SMB-Clients', 'SMB clients')}</div><div>${(cn.smb_clients || []).map((c) => `<span class="mono">${esc(c.ip)}</span>`).join(', ') || none}</div>
      <div>${L('NFS-Clients', 'NFS clients')}</div><div>${(cn.nfs_clients || []).map((c) => `<span class="mono">${esc(c.ip)}</span>`).join(', ') || none}</div>
      <div>${L('SSH-Sitzungen', 'SSH sessions')}</div><div>${(cn.ssh_sessions || []).map((ip) => `<span class="mono">${esc(ip)}</span>`).join(', ') || none}</div>
      <div>${L('Verbindungen', 'Connections')}</div><div>${L(`${cn.established ?? '–'} aktiv (Host-Netz)`, `${cn.established ?? '–'} active (host network)`)}</div>
      <div>${L('Top-Gegenstellen', 'Top remote hosts')}</div><div>${(cn.top_remote || []).slice(0, 8).map((r) => `<span class="mono">${esc(r.ip)}</span> <span class="muted small">(${r.conns})</span>`).join(', ') || '–'}</div></div>
      <h2 class="panel-h">${L('Netzwerk je Container', 'Network per container')}</h2>${nets.length ? `<table><tbody>${nets.slice(0, 10).map((g) => `<tr><td><div class="name">${avatar(g.name, g.icon)}<b>${esc(g.name)}</b></div></td><td class="r">↓ ${fmtBits(g.net_rx_bps)}</td><td class="r">↑ ${fmtBits(g.net_tx_bps)}</td></tr>`).join('')}</tbody></table>` : `<div class="muted small">${L('Kein nennenswerter Container-Traffic (Container im Host-Netz sind hier nicht einzeln messbar).', "No significant container traffic (containers on the host network can't be measured individually here).")}</div>`}`);
    const ls = (cn.listen || []).filter((l) => !l.ip.startsWith('127.') && l.ip !== '::1');
    setSlot('ports', ls.length ? `<div class="tbl-wrap"><table><thead><tr><th class="r">Port</th><th>Proto</th><th>${L('Adresse', 'Address')}</th><th>${L('Prozess', 'Process')}</th></tr></thead><tbody>
      ${ls.map((l) => `<tr><td class="r mono">${l.port}</td><td>${l.proto}</td><td class="mono small">${esc(l.ip)}${['0.0.0.0', '::'].includes(l.ip) ? ' ' + tag(L('alle Schnittstellen', 'all interfaces')) : ''}</td><td>${esc(l.proc || '?')}</td></tr>`).join('')}</tbody></table></div>`
      : `<div class="empty">${esc(cn.error || L('Keine Daten (Container braucht --network=host)', 'No data (container needs --network=host)'))}</div>`);
  },
};

/* ------------------------------------------------------------------ UniFi (nur lesend) */
const UKIND = { gateway: ['router', 'Gateway'], switch: ['lan', 'Switch'], ap: ['ap', 'Access Point'], other: ['server', L('Gerät', 'Device')] };
const mbit = (bps) => (bps == null ? '–' : fmtBits(bps / 8)); // UniFi liefert Bit/s, fmtBits erwartet Byte/s
const ustat = (l, v, cls = '', sub = '') => `<div class="stat"><div class="l">${l}</div><div class="v ${cls}">${v}</div>${sub ? `<div class="muted small">${sub}</div>` : ''}</div>`;
const sigCls = (dbm) => (dbm == null ? '' : dbm >= -60 ? 't-ok' : dbm >= -70 ? 't-warn' : 't-crit');
const UNIFI_SETUP = `<div class="panel mb"><h2>${L('UniFi verbinden', 'Connect UniFi')}</h2>
  <ol class="steps"><li>${L('In UniFi Network: <b>Einstellungen → Control Plane → Integrations</b>, dort <b>API-Key erstellen</b> und kopieren.', 'In UniFi Network: go to <b>Settings → Control Plane → Integrations</b>, then <b>Create API Key</b> and copy it.')}</li>
  <li>${L('In NAS Pulse unter <b>Einstellungen → UniFi</b> die Adresse der UDM eintragen (ihre eigene IP, z. B. <code>https://192.168.1.1</code> – steht ein Modem davor, oft eine andere) und den Schlüssel einfügen.', 'In NAS Pulse, under <b>Settings → UniFi</b>, enter the address of the UDM (its own IP, e.g. <code>https://192.168.1.1</code> – if there’s a modem in front of it, often a different one) and paste the key.')}</li>
  <li>${L('<b>Verbindung testen</b>, dann <b>Speichern</b>. Nach ein paar Sekunden erscheinen hier Geräte und Clients.', '<b>Test connection</b>, then <b>Save</b>. After a few seconds, devices and clients show up here.')}</li></ol>
  <div class="muted small mb">${L('NAS Pulse liest nur – es ändert nichts an deinem Netz. Der Schlüssel bleibt auf dem Server und wird nie an den Browser geschickt.', 'NAS Pulse only reads – it never changes anything on your network. The key stays on the server and is never sent to the browser.')}</div>
  <a class="btn small primary" href="#settings" data-act="ui:unifi-setup">${ico('settings')} ${L('Zu den Einstellungen', 'Go to settings')}</a></div>`;
PAGES.unifi = {
  title: L('UniFi-Netz', 'UniFi network'),
  sub: L('Geräte, Clients und Internet deiner UniFi-Konsole – nur lesend, alle 30 Sekunden.', 'Devices, clients and internet from your UniFi console – read-only, every 30 seconds.'),
  mount: () => `<div data-slot="u-msg"></div><div data-slot="u-stats"></div>
    <div class="panel mb"><div class="panel-h">${L('Geräte', 'Devices')} <span class="right" data-slot="u-meta"></span></div><div data-slot="u-devs" data-hold></div></div>
    <div class="panel"><div class="panel-h"><span data-slot="u-cl-h">Clients</span></div><div data-slot="u-cl" data-hold data-grow></div><div class="muted small" data-slot="u-cl-note"></div></div>`,
  update(s) {
    const u = s.unifi || {};
    if (!u.enabled) {
      setSlot('u-msg', UNIFI_SETUP); setSlot('u-stats', ''); setSlot('u-meta', '');
      setSlot('u-devs', `<div class="empty">${L('Noch nicht verbunden', 'Not connected yet')}</div>`); setSlot('u-cl', `<div class="empty">${L('Noch nicht verbunden', 'Not connected yet')}</div>`); setSlot('u-cl-note', '');
      return;
    }
    setSlot('u-msg', u.ok === false ? `<div class="banner bad">${ico('warn')} <b>${L('UniFi nicht erreichbar:', 'UniFi unreachable:')}</b> ${esc(u.error || L('unbekannter Fehler', 'unknown error'))}${u.devices ? ` <span class="small">${L('– unten der letzte bekannte Stand.', '– showing the last known state below.')}</span>` : ''} <a href="#settings" data-act="ui:unifi-setup">${L('Einstellungen prüfen', 'Check settings')}</a></div>` : '');
    if (!u.devices) { setSlot('u-devs', `<div class="empty">${L('Noch keine Daten', 'No data yet')}</div>`); setSlot('u-cl', ''); return; }
    const sm = u.summary || {}, c = u.clients || {}, w = u.wan || {};
    setSlot('u-stats', `<div class="stat-row">
      ${ustat(L('Geräte online', 'Devices online'), `${sm.online}/${sm.total}`, sm.down?.length ? 'crit' : 'ok', sm.down?.length ? L('weg: ', 'down: ') + esc(sm.down.join(', ')) : L('alle erreichbar', 'all reachable'))}
      ${ustat('Clients', n0(c.total), '', L(`${n0(c.wireless)} WLAN · ${n0(c.wired)} Kabel${c.vpn ? ` · ${n0(c.vpn)} VPN` : ''}`, `${n0(c.wireless)} Wi-Fi · ${n0(c.wired)} wired${c.vpn ? ` · ${n0(c.vpn)} VPN` : ''}`))}
      ${w.rx_bps != null ? ustat('Internet ↓', mbit(w.rx_bps), '', w.down_mbps ? `Speedtest ${n0(w.down_mbps)} Mbit/s` : L('gerade', 'right now')) : ''}
      ${w.rx_bps != null ? ustat('Internet ↑', mbit(w.tx_bps), '', w.up_mbps ? `Speedtest ${n0(w.up_mbps)} Mbit/s` : L('gerade', 'right now')) : ''}
      ${w.latency_ms != null ? ustat(L('Latenz (UDM)', 'Latency (UDM)'), n0(w.latency_ms) + ' ms', w.latency_ms > 60 ? 'warn' : '', w.drops ? L(`${w.drops} Abbrüche gemeldet`, `${w.drops} ${w.drops === 1 ? 'drop' : 'drops'} reported`) : '') : ''}
      ${w.isp ? ustat(L('Anbieter', 'ISP'), esc(w.isp), '', w.ip ? `<span class="mono">${esc(w.ip)}</span>` : '') : ''}
      ${ustat(L('Firmware-Updates', 'Firmware updates'), n0(sm.updates), sm.updates ? 'warn' : 'ok', sm.updates ? L('in UniFi einspielen', 'install in UniFi') : L('alles aktuell', 'all up to date'))}</div>`);
    const con = (u.console || '').replace(/\/proxy\/network\/?$/, '');
    setSlot('u-meta', `<span class="muted small">UniFi Network ${esc(u.version || '')} · Site ${esc(u.site || '')} · ${ago(u.ts)}</span>${con ? ` <a class="btn small icon" href="${esc(con)}" target="_blank" rel="noopener" data-tip="${L('UniFi öffnen', 'Open UniFi')}" aria-label="${L('UniFi öffnen', 'Open UniFi')}">${ico('ext')}</a>` : ''}`);
    setSlot('u-devs', `<div class="tbl-wrap"><table class="utbl"><thead><tr><th>${L('Gerät', 'Device')}</th><th>Status</th><th>IP</th><th class="r">Clients</th><th>CPU</th><th>RAM</th><th class="r">Uplink ↓ / ↑</th><th class="r">${L('Läuft seit', 'Uptime')}</th><th>Firmware</th></tr></thead><tbody>
      ${u.devices.map((d) => {
        const [ic, kt] = UKIND[d.kind] || UKIND.other, on = d.state === 'ONLINE';
        const radios = (d.radios || []).filter((r) => r.retries != null).map((r) => `<span class="${r.retries > 15 ? 't-warn' : ''}">${n1(r.ghz, r.ghz % 1 ? 1 : 0)} GHz ${n0(r.retries)} %</span>`).join(' · ');
        return `<tr class="${on ? '' : 'stale'}"><td><div class="name"><span class="picon" data-tip="${kt}">${ico(ic)}</span><div><b>${esc(d.name)}</b><div class="muted small">${esc(d.model || kt)}${radios ? ` · <span data-tip="${L('WLAN-Wiederholungen – hoch heisst Störungen oder schlechter Empfang', 'Wi-Fi retries – high means interference or poor reception')}">${L('Wdh.', 'Retries')} ${radios}</span>` : ''}</div></div></div></td>
          <td><span class="dot ${on ? 'ok' : d.state === 'UPDATING' || d.state === 'GETTING_READY' ? 'warn' : 'crit'}"></span> ${esc(d.state_txt)}</td>
          <td class="mono small">${esc(d.ip || '–')}</td><td class="r">${on ? n0(d.clients) : '–'}</td>
          <td>${d.cpu != null ? `<div class="cell-bar">${bar(d.cpu)}<span class="num small">${n0(d.cpu)} %</span></div>` : '–'}</td>
          <td>${d.mem != null ? `<div class="cell-bar">${bar(d.mem, lvl(d.mem, 75, 90))}<span class="num small">${n0(d.mem)} %</span></div>` : '–'}</td>
          <td class="r small">${d.rx_bps != null ? `${mbit(d.rx_bps)} / ${mbit(d.tx_bps)}` : '–'}</td>
          <td class="r small">${d.uptime != null ? fmtDur(d.uptime) : '–'}</td>
          <td class="small"><span class="mono">${esc(d.fw || '–')}</span>${d.fw_update ? ' ' + tag('Update', 'warn') : ''}</td></tr>`;
      }).join('')}</tbody></table></div>`);
    const top = c.top || [];
    if (c.rates) {
      setSlot('u-cl-h', L('Clients nach Datenverkehr <span class="note">(gerade)</span>', 'Clients by traffic <span class="note">(right now)</span>'));
      setSlot('u-cl', top.length ? `<div class="tbl-wrap"><table><thead><tr><th>Client</th><th>IP</th><th class="r">${L('Gerade', 'Now')}</th><th class="r">${L('Seit Verbindung', 'Since connected')}</th><th>${L('WLAN', 'Wi-Fi')}</th><th class="r">${L('Zufriedenheit', 'Satisfaction')}</th></tr></thead><tbody>
        ${top.slice(0, 15).map((x) => `<tr><td><div class="name"><span class="picon" data-tip="${x.type === 'WIRED' ? L('Kabel', 'Wired') : L('WLAN', 'Wi-Fi')}">${ico(x.type === 'WIRED' ? 'plug' : 'unifi')}</span><b>${esc(x.name)}</b></div></td>
          <td class="mono small">${esc(x.ip || '–')}</td><td class="r">${x.rate ? fmtBits(x.rate) : `<span class="muted">${L('ruhig', 'idle')}</span>`}</td><td class="r small">${fmtD(x.total)}</td>
          <td class="small">${x.type === 'WIRED' ? `<span class="muted">${L('Kabel', 'wired')}</span>` : `${esc(x.ssid || '')} <span class="${sigCls(x.signal)}">${x.signal != null ? x.signal + ' dBm' : ''}</span>`}</td>
          <td class="r">${x.satisfaction != null ? pct(x.satisfaction, x.satisfaction >= 80 ? 'low' : x.satisfaction >= 50 ? 'mid' : 'high') : '–'}</td></tr>`).join('')}</tbody></table></div>` : `<div class="empty">${L('Keine Clients', 'No clients')}</div>`);
      setSlot('u-cl-note', L('Signal: ab −60 dBm gut, unter −70 dBm schwach. Zufriedenheit ist UniFis eigene Bewertung der Verbindung.', 'Signal: −60 dBm or better is good, below −70 dBm is weak. Satisfaction is UniFi’s own rating of the connection.'));
    } else {
      setSlot('u-cl-h', L('Zuletzt verbundene Clients', 'Recently connected clients'));
      setSlot('u-cl', top.length ? `<div class="tbl-wrap"><table><thead><tr><th>Client</th><th>IP</th><th>${L('Über', 'Via')}</th><th class="r">${L('Verbunden', 'Connected')}</th></tr></thead><tbody>
        ${top.slice(0, 15).map((x) => `<tr><td><div class="name"><span class="picon">${ico(x.type === 'WIRED' ? 'plug' : x.type === 'VPN' || x.type === 'TELEPORT' ? 'security' : 'unifi')}</span><b>${esc(x.name)}</b></div></td>
          <td class="mono small">${esc(x.ip || '–')}</td><td class="small">${esc(x.via || '–')}</td><td class="r small">${x.since ? ago(Date.parse(x.since) / 1000) : '–'}</td></tr>`).join('')}</tbody></table></div>` : `<div class="empty">${L('Keine Clients', 'No clients')}</div>`);
      setSlot('u-cl-note', L('Datenraten je Client liefert nur die ältere UniFi-Schnittstelle, und die gibt deine Konsole mit dem API-Key nicht heraus. Geräte, Clients und Internet funktionieren trotzdem.', 'Per-client data rates only come from the older UniFi API, and your console doesn’t expose it with the API key. Devices, clients and internet still work.'));
    }
  },
};

PAGES.storage = {
  title: L('Speicher', 'Storage'),
  sub: L('Platten, Belegung und wer gerade liest oder schreibt.', 'Disks, usage and who is reading or writing right now.'),
  mount: () => `<div data-slot="parity"></div>
    <div class="panel mb"><div class="panel-h">${L('Speicher-Prognose', 'Storage forecast')} ${info(L('Aus dem Verlauf der Belegung: Wie schnell wächst der Speicher, und wann ist er voll? Rechnet mit den letzten 60 Tagen.', 'Based on usage history: how fast is storage growing, and when will it be full? Uses the last 60 days.'))}</div><div data-slot="cap"></div></div>
    <div class="panel mb"><h2>${L('Platten', 'Disks')}</h2><div data-slot="disks"></div></div>
    <div class="panel mb"><div class="panel-h">${L('Plattengesundheit (SMART)', 'Disk health (SMART)')} ${info(L('NAS Pulse liest die SMART-Werte (bei Unraid aus dessen eigener Prüfung, sonst mit smartctl), merkt sich den Stand und warnt, sobald sich ein Wert verschlechtert. Schlafende Platten werden dafür nicht geweckt.', 'NAS Pulse reads the SMART values (on Unraid from its own check, otherwise with smartctl), remembers them and warns as soon as a value gets worse. Spun-down disks are not woken up for this.') + ' ' + L('„SMART-Fehler“ heisst dasselbe wie im Unraid-Dashboard: Eines der überwachten Attribute (Standard 5, 187, 197, 198, 199) ist über 0. In Unraid quittierte Fehler meldet NAS Pulse erst wieder, wenn sie schlechter werden.', '“SMART error” means the same as on the Unraid dashboard: one of the monitored attributes (default 5, 187, 197, 198, 199) is above 0. Errors acknowledged in Unraid are only reported again once they get worse.'))}</div><div data-slot="smart"></div></div>
    <div class="grid g2 mb hlists"><div class="panel"><div class="panel-h">${L('Schlafen & Aufwachen (24 h)', 'Standby & wake-ups (24 h)')} ${info(L('Wie lange die Festplatten geschlafen haben und wer sie geweckt hat. Jedes Aufwachen kostet Strom und Zeit – oft sind es Medienscans, Downloads oder der Mover.', 'How long the disks were spun down and what woke them up. Every wake-up costs power and time – often it’s media scans, downloads or the mover.'))}</div><div data-slot="sleep"></div></div>
      <div class="panel"><div class="panel-h">Backups ${info(L('Jedes Backup meldet sich nach dem Lauf bei NAS Pulse. Bleibt die Meldung aus, gibt es eine Warnung.', 'Every backup checks in with NAS Pulse after it runs. If a check-in doesn’t arrive, you get a warning.'))}<span class="right"><button class="btn small" data-act="bk:help">${L('Einrichten', 'Set up')}</button></span></div><div data-slot="backups"></div><div data-slot="bkhelp"></div></div></div>
    <div class="panel"><h2>${L('Festplatten-Aktivität (live)', 'Disk activity (live)')}</h2><div data-slot="io"></div></div>`,
  update(s) {
    this.extras(s);
    const ur = s.disks.unraid, io = s.disks.io || [];
    const iom = Object.fromEntries(io.map((d) => [d.name, d]));
    if (ur?.kind === 'linux') { this.linux(ur, iom); return this.io(io); }
    if (!ur) {
      setSlot('parity', `<div class="panel mb"><div class="empty">${L('Unraid-Status nicht verfügbar – Pfad <code>/var/local/emhttp</code> → <code>/host/emhttp</code> (nur lesend) im Template mounten.', 'Unraid status not available – mount the path <code>/var/local/emhttp</code> → <code>/host/emhttp</code> (read-only) in the template.')}</div></div>`);
      setSlot('disks', '<div class="empty">–</div>');
    } else {
      const p = ur.parity;
      const smr = Object.fromEntries((s.diskwatch?.smart || []).map((r) => [r.name, r]));
      // Warnzeile wie im Unraid-Dashboard: „Array has 3 heat warnings. 1 SMART error.“
      const hot = ur.devices.filter((d) => !d.spun_down && (d.temp_state === 'warn' || d.temp_state === 'crit'));
      const serr = Object.values(smr).filter((r) => r.verdict?.state === 'error' || r.verdict?.state === 'failed');
      const warnParts = [];
      if (hot.length) warnParts.push(`${L(`${hot.length} ${hot.length === 1 ? 'Hitzewarnung' : 'Hitzewarnungen'}`, `${hot.length} heat ${hot.length === 1 ? 'warning' : 'warnings'}`)} <span class="muted">(${hot.map((d) => `${esc(d.name)} ${n0(d.temp)} °C`).join(', ')})</span>`);
      if (serr.length) warnParts.push(`${L(`${serr.length} SMART-Fehler`, `${serr.length} SMART ${serr.length === 1 ? 'error' : 'errors'}`)} <span class="muted">(${serr.map((r) => `${esc(r.name)}: ${r.verdict.state === 'failed' ? 'FAILED' : esc(smartFlags(r.verdict.flags))}`).join('; ')})</span>`);
      const crit = hot.some((d) => d.temp_state === 'crit') || serr.some((r) => r.verdict.state === 'failed');
      const warnLine = warnParts.length ? `<div class="${crit ? 't-crit' : 't-warn'}" style="display:flex;gap:8px;align-items:flex-start;margin:0 0 10px"><span style="width:18px;flex:none">${ico('warn')}</span><span>${warnParts.join(' · ')}</span></div>` : '';
      setSlot('parity', `<div class="panel mb"><div class="panel-h">Array: ${esc(ur.array_state === 'STARTED' ? L('gestartet', 'started') : ur.array_state)} <span class="right muted small">Unraid ${esc(ur.version || '')}</span></div>
        ${warnLine}${p.active ? `<b>${esc(p.label)}${p.paused ? L(' (pausiert)', ' (paused)') : ''}</b><div class="prog">${bar(p.pct, 'accent')}<span class="num">${n1(p.pct, 2)} %</span><b>${p.eta_s ? L('noch ca. ' + fmtDur(p.eta_s), 'about ' + fmtDur(p.eta_s) + ' left') : ''}</b></div>
          <div class="muted small" style="margin-top:6px">${p.speed_bps ? L('Geschwindigkeit ', 'Speed ') + fmtRate(p.speed_bps) + ' · ' : ''}${L(`Fehler bisher: ${p.errors ?? 0} · Zugriffe aufs Array sind währenddessen langsamer.`, `Errors so far: ${p.errors ?? 0} · Array access is slower in the meantime.`)}</div>`
          : `<div class="kv"><div>${L('Letzte Paritätsprüfung', 'Last parity check')}</div><div>${p.last_check_ts ? fmtTime(p.last_check_ts) + ' (' + ago(p.last_check_ts) + ')' : L('unbekannt', 'unknown')} · ${p.last_errors ? `<span class="t-warn">${L(`${p.last_errors} Fehler`, `${p.last_errors} ${p.last_errors === 1 ? 'error' : 'errors'}`)}</span>` : L('0 Fehler', '0 errors')}</div>
          <div>${L('Deaktiviert / ungültig / fehlend', 'Disabled / invalid / missing')}</div><div>${ur.num_disabled} / ${ur.num_invalid} / ${ur.num_missing}</div></div>`}</div>`);
      setSlot('disks', `<div class="tbl-wrap"><table><thead><tr><th>${L('Platte', 'Disk')}</th><th>${L('Modell / Seriennr.', 'Model / serial no.')}</th><th>${L('Typ', 'Type')}</th><th class="r">Temp</th><th>SMART</th><th>Status</th><th class="r">${L('Fehler', 'Errors')}</th><th>${L('Belegt', 'Used')}</th><th class="r">${L('Lesen / Schreiben', 'Read / write')}</th></tr></thead><tbody>
        ${ur.devices.map((d) => {
          const used = d.size ? ((d.size - d.free) / d.size) * 100 : null, x = iom[d.device] || {};
          const lim = d.rotational ? 50 : 65;
          const tc = d.temp_state ? { ok: 't-ok', warn: 't-warn', crit: 't-crit' }[d.temp_state] || '' : tcls(d.temp, lim, lim + 6);
          const ttip = d.temp_hot != null ? ` data-tip="${L(`Unraid: Warnung ab ${n0(d.temp_hot + 1)} °C, Alarm ab ${n0(d.temp_max + 1)} °C`, `Unraid: warning from ${n0(d.temp_hot + 1)} °C, alarm from ${n0(d.temp_max + 1)} °C`)}"` : '';
          return `<tr><td><span class="dot ${d.status === 'DISK_OK' ? 'ok' : 'crit'}"></span> <b>${esc(d.name)}</b> <span class="muted small">${esc(d.device || '')}</span></td>
            <td class="small mono">${esc(d.id || '–')}</td><td>${esc(d.type || '')}${d.fs ? ' <span class="muted small">' + esc(d.fs) + '</span>' : ''}</td>
            <td class="r ${tc}"${ttip}>${d.spun_down ? `<span class="muted">${L('schläft', 'standby')}</span>` : d.temp != null ? n0(d.temp) + ' °C' : '–'}</td>
            <td>${smartCell(smr[d.name])}</td>
            <td class="small">${esc((d.status || '').replace('DISK_', ''))}</td><td class="r ${d.errors ? 't-crit' : ''}">${d.errors}</td>
            <td>${used != null ? `<div class="cell-bar">${bar(used, lvl(used, 80, 92))}<span class="small num">${fmtD(d.size - d.free)} / ${fmtD(d.size)}</span></div>` : '–'}</td>
            <td class="r small">${x.read_bps != null ? fmtRate(x.read_bps) + ' / ' + fmtRate(x.write_bps) : '–'}</td></tr>`;
        }).join('')}</tbody></table></div>`);
    }
    this.io(io);
  },
  io(io) {
    setSlot('io', io.length ? `<div class="tbl-wrap"><table><thead><tr><th>${L('Gerät', 'Device')}</th><th class="r">${L('Lesen', 'Read')}</th><th class="r">${L('Schreiben', 'Write')}</th><th>${L('Auslastung', 'Utilization')}</th></tr></thead><tbody>
      ${io.map((d) => `<tr><td><b>${esc(d.label || d.name)}</b> <span class="muted small">${esc(d.label ? d.name : '')}</span></td><td class="r">${fmtRate(d.read_bps)}</td><td class="r">${fmtRate(d.write_bps)}</td>
      <td>${d.util != null ? `<div class="cell-bar">${bar(d.util)}<span class="small num">${n0(d.util)} %</span></div>` : '–'}</td></tr>`).join('')}</tbody></table></div>
      <div class="muted small" style="margin-top:6px">${L('Wer liest/schreibt? → Übersicht bzw. Prozesse (Spalten Lesen/Schreiben).', 'Who is reading/writing? → Overview or Processes (Read/Write columns).')}</div>` : `<div class="empty">${L('Keine Daten', 'No data')}</div>`);
  },
  linux(ur, iom) {
    const vols = ur.volumes || [];
    setSlot('parity', `<div class="panel mb"><div class="panel-h">${L('Dateisysteme', 'File systems')} <span class="right muted small">${esc(ur.os || 'Linux')}</span></div>
      ${vols.length ? `<div class="tbl-wrap"><table><thead><tr><th>${L('Eingehängt unter', 'Mounted at')}</th><th>${L('Typ', 'Type')}</th><th>${L('Quelle', 'Source')}</th><th>${L('Belegt', 'Used')}</th><th class="r">${L('Frei', 'Free')}</th></tr></thead><tbody>
        ${vols.map((v) => { const pct = v.size ? (v.used / v.size) * 100 : null;
          return `<tr><td><b>${esc(v.name)}</b>${v.network ? ` <span class="muted small">${L('Netzlaufwerk', 'network drive')}</span>` : ''}</td><td class="small">${esc(v.fs)}</td><td class="small mono">${esc(v.source)}</td>
          <td>${pct != null ? `<div class="cell-bar">${bar(pct, lvl(pct, 80, 92))}<span class="small num">${fmtD(v.used)} / ${fmtD(v.size)}</span></div>` : '–'}</td><td class="r small">${fmtD(v.free)}</td></tr>`; }).join('')}</tbody></table></div>`
        : `<div class="empty">${L('Keine Dateisysteme gefunden.', 'No file systems found.')}</div>`}
      ${ur.rootfs ? '' : `<div class="muted small" style="margin-top:8px">${L('Tipp: Mit <code>/:/host/root:ro,rslave</code> im Container sieht NAS Pulse alle Dateisysteme zuverlässig (steht so in der docker-compose.yml).', 'Tip: with <code>/:/host/root:ro,rslave</code> in the container, NAS Pulse reliably sees all file systems (that’s how it’s set in docker-compose.yml).')}</div>`}</div>`);
    setSlot('disks', ur.devices.length ? `<div class="tbl-wrap"><table><thead><tr><th>${L('Platte', 'Disk')}</th><th>${L('Modell / Seriennr.', 'Model / serial no.')}</th><th>${L('Typ', 'Type')}</th><th class="r">${L('Grösse', 'Size')}</th><th class="r">Temp</th><th class="r">${L('Lesen / Schreiben', 'Read / write')}</th></tr></thead><tbody>
      ${ur.devices.map((d) => { const x = iom[d.device] || {}, lim = d.rotational ? 50 : 65;
        return `<tr><td><b>${esc(d.name)}</b></td><td class="small mono">${esc(d.id || '–')}</td><td>${esc(d.type || '')}</td><td class="r small">${fmtD(d.size)}</td>
          <td class="r ${tcls(d.temp, lim, lim + 6)}">${d.temp != null ? n0(d.temp) + ' °C' : `<span class="muted" data-tip="${L('Für HDD/SATA-SSD braucht es das Kernelmodul drivetemp (modprobe drivetemp)', 'HDDs/SATA SSDs need the drivetemp kernel module (modprobe drivetemp)')}">–</span>`}</td>
          <td class="r small">${x.read_bps != null ? fmtRate(x.read_bps) + ' / ' + fmtRate(x.write_bps) : '–'}</td></tr>`; }).join('')}</tbody></table></div>` : `<div class="empty">${L('Keine Platten gefunden.', 'No disks found.')}</div>`);
  },
  extras(s) {
    const dw = s.diskwatch || {};
    // Prognose
    const cap = dw.capacity || [];
    setSlot('cap', cap.length ? `<div class="capgrid">${cap.map((c) => {
      const st = c.status, cls = st === 'crit' ? 'crit' : st === 'warn' ? 'warn' : '';
      const big = st === 'collect' ? L('sammelt Daten', 'collecting data') : st === 'flat' ? L('wächst kaum', 'barely growing') : c.days_left > 3650 ? L('über 10 Jahre', 'over 10 years') : fmtDays(c.days_left);
      const sub = st === 'collect' ? L(`Prognose nach 2 Tagen Aufzeichnung${c.span_days ? ` (bisher ${n1(c.span_days, 1)} Tage)` : ''}`, `Forecast after 2 days of recording${c.span_days ? ` (so far ${n1(c.span_days, 1)} days)` : ''}`)
        : st === 'flat' ? L('kein messbarer Zuwachs in den letzten Wochen', 'no measurable growth in recent weeks') : L(`voll ca. ${new Date(c.full_ts * 1000).toLocaleDateString(LOC, { month: 'long', year: 'numeric' })} · +${fmtD(c.per_day * 30)} pro Monat`, `full around ${new Date(c.full_ts * 1000).toLocaleDateString(LOC, { month: 'long', year: 'numeric' })} · +${fmtD(c.per_day * 30)} per month`);
      return `<div class="capcard ${cls}"><div class="l">${esc(c.name)}</div><div class="v">${esc(big)}</div>
        <div class="cell-bar">${bar(c.pct, lvl(c.pct, 80, 92))}<span class="small num">${n0(c.pct)} %</span></div>
        <div class="muted small">${L(`${fmtD(c.used)} von ${fmtD(c.size)} belegt`, `${fmtD(c.used)} of ${fmtD(c.size)} used`)} · ${esc(sub)}</div></div>`; }).join('')}</div>`
      : `<div class="empty">${onUnraid() ? L('Keine Belegungsdaten – Unraid-Status wird gebraucht.', 'No usage data – Unraid status is required.') : L('Noch keine Belegungsdaten – kommt nach ein paar Sekunden.', 'No usage data yet – arrives in a few seconds.')}</div>`);
    // SMART
    const sm = dw.smart || [];
    const A = (a, k) => (a[k] == null ? '–' : n0(a[k]));
    setSlot('smart', dw.smart_src === false ? (onUnraid() ? `<div class="empty">${L('Unraid liefert keine SMART-Daten unter <code>/var/local/emhttp/smart</code> – meist erst nach dem ersten Array-Start vorhanden.', 'Unraid provides no SMART data under <code>/var/local/emhttp/smart</code> – usually only available after the first array start.')}</div>`
      : `<div class="empty">${L('Für SMART-Werte braucht NAS Pulse Zugriff auf die Platten: in der docker-compose.yml <code>privileged: true</code> setzen und neu starten. Der Rest läuft auch ohne.', 'For SMART values, NAS Pulse needs access to the disks: set <code>privileged: true</code> in docker-compose.yml and restart. Everything else works without it.')}</div>`)
      : sm.length ? `<div class="tbl-wrap"><table class="utbl"><thead><tr><th>${L('Platte', 'Disk')}</th><th>${L('Zustand', 'Condition')}</th><th class="r">${L('Betriebsstunden', 'Power-on hours')}</th><th class="r" data-tip="${L('wiederzugewiesene Sektoren', 'reallocated sectors')}">Realloc.</th><th class="r" data-tip="${L('schwebende Sektoren – wichtigster Frühwarnwert', 'pending sectors – the most important early warning sign')}">${L('Schwebend', 'Pending')}</th><th class="r" data-tip="${L('nicht lesbare / nicht korrigierbare Sektoren', 'unreadable / uncorrectable sectors')}">${L('Unlesbar', 'Unreadable')}</th><th class="r" data-tip="${L('Übertragungsfehler – meist Kabel oder Stecker', 'transfer errors – usually a cable or connector')}">CRC</th><th class="r" data-tip="${L('SSD: Abnutzung', 'SSD: wear')}">${L('Abnutzung', 'Wear')}</th><th>${L('seit Beobachtung', 'Since tracking began')}</th></tr></thead><tbody>
        ${sm.map((d) => { const a = d.attrs || {}, dl = Object.entries(d.delta || {});
          return `<tr><td><span class="dot ${d.level === 'ok' ? 'ok' : d.level}"></span> <b>${esc(d.name)}</b></td>
          <td>${tag(d.level === 'ok' ? (a.health === 'FAILED' ? 'FAILED' : L('gut', 'good')) : d.level === 'warn' ? L('beobachten', 'watch') : L('ersetzen planen', 'plan replacement'), d.level === 'ok' ? 'ok' : d.level)}
            ${d.verdict?.state === 'error' ? `<div class="small t-warn" style="margin-top:3px">${L('SMART-Fehler', 'SMART error')}: ${esc(smartFlags(d.verdict.flags))}</div>`
              : d.verdict?.state === 'ack' ? `<div class="small muted" style="margin-top:3px">${L('in Unraid quittiert', 'acknowledged in Unraid')}: ${esc(smartFlags(d.verdict.flags))}</div>` : ''}</td>
          <td class="r small">${a.hours != null ? `${n0(a.hours)} h <span class="muted">(${n1(a.hours / 8766, 1)} ${L('J.', 'yrs')})</span>` : '–'}</td>
          <td class="r ${a.realloc ? 't-warn' : ''}">${d.nvme ? '–' : A(a, 'realloc')}</td><td class="r ${a.pending ? 't-crit' : ''}">${d.nvme ? '–' : A(a, 'pending')}</td>
          <td class="r ${a.offline_unc || a.uncorrect || a.media_err ? 't-crit' : ''}">${d.nvme ? A(a, 'media_err') : n0((a.offline_unc || 0) + (a.uncorrect || 0))}</td>
          <td class="r ${a.crc ? 't-warn' : ''}">${d.nvme ? '–' : A(a, 'crc')}</td><td class="r">${d.nvme ? `${A(a, 'wear')} %` : '–'}</td>
          <td class="small">${dl.length ? dl.map(([k, v]) => `<span class="${v > 0 ? 't-warn' : ''}">${v > 0 ? '+' : ''}${n0(v)} ${esc(SMART_L[k] || k)}</span>`).join(', ') : `<span class="muted">${L(`unverändert seit ${new Date(d.since * 1000).toLocaleDateString(LOC)}`, `unchanged since ${new Date(d.since * 1000).toLocaleDateString(LOC)}`)}</span>`}</td></tr>`; }).join('')}
        </tbody></table></div><div class="muted small" style="margin-top:6px">${L('Wiederzugewiesene Sektoren sind nicht sofort ein Problem – wichtig ist, ob es <b>mehr</b> werden. Schwebende oder unlesbare Sektoren: Backup prüfen und Ersatz bestellen.', 'Reallocated sectors aren’t an immediate problem – what matters is whether there are <b>more</b> of them over time. Pending or unreadable sectors: check your backup and order a replacement.')}</div>`
      : `<div class="empty">${L('Noch keine SMART-Werte gelesen – kommt nach ein paar Minuten.', 'No SMART values read yet – they arrive in a few minutes.')}</div>`);
    // Schlafen & Aufwachen
    const sl = dw.sleep || [];
    setSlot('sleep', sl.length ? `<table><thead><tr><th>${L('Platte', 'Disk')}</th><th>${L('jetzt', 'Now')}</th><th>${L('geschlafen', 'Spun down')}</th><th class="r">${L('geweckt', 'Wake-ups')}</th><th>${L('meist durch', 'Mostly by')}</th></tr></thead><tbody>
      ${sl.map((d) => `<tr><td><b>${esc(d.name)}</b></td><td>${d.asleep ? tag(L('schläft', 'standby'), 'info') : tag(L('läuft', 'active'))}</td>
        <td>${d.sleep_pct != null ? `<div class="cell-bar">${bar(d.sleep_pct, 'accent')}<span class="small num">${n0(d.sleep_pct)} %</span></div>` : '–'}</td>
        <td class="r">${d.wakes}×</td><td class="small">${d.causes?.length ? d.causes.map(([n, k]) => `${esc(n)}${k > 1 ? ` <span class="muted">${k}×</span>` : ''}`).join(', ') : '<span class="muted">–</span>'}</td></tr>`).join('')}</tbody></table>
      ${(dw.wakes || []).length ? `<div class="muted small" style="margin:12px 0 4px">${L('Zuletzt aufgewacht', 'Recent wake-ups')}</div><div class="wakes">${dw.wakes.slice(0, 6).map((w) => `<div><span class="muted small">${fmtTime(w.ts)}</span> <b>${esc(w.disk)}</b> ← ${w.by?.length ? w.by.map(esc).join(', ') : `<span class="muted">${L('unbekannt', 'unknown')}</span>`}</div>`).join('')}</div>` : ''}
      <div class="muted small" style="margin-top:8px">${L('„Geweckt durch“ ist eine Schätzung: wer im Moment des Aufwachens auf Platten zugegriffen hat.', '“Woken by” is an estimate: whatever was accessing the disks at the moment they woke up.')}</div>`
      : `<div class="empty">${onUnraid() ? L('Keine drehenden Platten gefunden.', 'No spinning disks found.') : L('Ob Platten schlafen, sieht NAS Pulse nur auf Unraid – andere Systeme verraten das nicht, ohne die Platte anzufassen.', 'NAS Pulse can only tell whether disks are spun down on Unraid – other systems don’t reveal it without touching the disk.')}</div>`);
    // Backups
    const bk = s.backups || [];
    setSlot('backups', bk.length ? `<table><thead><tr><th>Backup</th><th>${L('zuletzt erfolgreich', 'Last success')}</th><th>Status</th><th></th></tr></thead><tbody>
      ${bk.map((b) => `<tr><td><b>${esc(b.name)}</b><div class="muted small">${L(`alle ${b.days < 1 ? n0(b.days * 24) + ' h' : n1(b.days, b.days % 1 ? 1 : 0) + ' Tage'} erwartet · ${n0(b.count)} Meldungen`, `expected every ${b.days < 1 ? n0(b.days * 24) + ' h' : n1(b.days, b.days % 1 ? 1 : 0) + (b.days === 1 ? ' day' : ' days')} · ${n0(b.count)} ${b.count === 1 ? 'check-in' : 'check-ins'}`)}</div>${b.info ? `<div class="muted small">${esc(b.info.tool)}${b.info.storage ? ` → ${esc(b.info.storage)}` : ''}${b.info.files ? L(` · ${n0(b.info.files)} Dateien, ${fmtB(b.info.size)}`, ` · ${n0(b.info.files)} ${b.info.files === 1 ? 'file' : 'files'}, ${fmtB(b.info.size)}`) : ''}${b.info.new_size ? L(` · ${fmtB(b.info.new_size)} neu`, ` · ${fmtB(b.info.new_size)} new`) : ''}${b.info.duration != null ? ` · ${fmtDur(b.info.duration)}` : ''}</div>` : ''}</td>
        <td class="small">${b.last_ok_ts ? `${fmtTime(b.last_ok_ts)}<div class="muted">${ago(b.last_ok_ts)}</div>` : `<span class="muted">${L('noch nie', 'never')}</span>`}</td>
        <td>${b.overdue ? tag(L('überfällig', 'overdue'), 'crit') : b.status === 'fail' ? tag(L('Fehler', 'failed'), 'crit') : tag('ok', 'ok')}${b.status === 'fail' && b.msg ? `<div class="muted small">${esc(b.msg)}</div>` : ''}</td>
        <td class="r"><button class="btn small icon" data-act="bk:del" data-job="${esc(b.name)}" aria-label="${L('Überwachung entfernen', 'Stop monitoring')}" data-tip="${L('Überwachung entfernen', 'Stop monitoring')}">${ico('xc')}</button></td></tr>`).join('')}</tbody></table>`
      : `<div class="empty">${L('Noch kein Backup hat sich gemeldet. Unter „Einrichten“ steht, wie das geht.', 'No backup has checked in yet. “Set up” explains how.')}</div>`);
  },
};

// Unraids überwachte SMART-Attribute (Settings → Disk Settings → SMART notification)
const SMART_ID = { 5: L('wiederzugewiesene Sektoren', 'reallocated sectors'), 187: L('nicht korrigierbare Fehler', 'uncorrectable errors'), 188: L('Zeitüberschreitungen', 'timeouts'),
  197: L('schwebende Sektoren', 'pending sectors'), 198: L('unlesbare Sektoren', 'unreadable sectors'), 199: L('Übertragungsfehler (Kabel)', 'transfer errors (cable)') };
const smartFlags = (fl) => (fl || []).map((f) => (f.failing ? `${f.id} ${f.name}: FAILING_NOW` : `${n0(f.raw)} ${SMART_ID[f.id] || String(f.name).replace(/_/g, ' ')}`)).join(', ');
// Spalte SMART in der Plattentabelle – dasselbe Urteil wie im Unraid-Dashboard
const smartCell = (r) => {
  const v = r?.verdict;
  if (!v) return `<span class="muted">–</span>`;
  if (v.state === 'failed') return tag('FAILED', 'crit');
  if (v.state === 'error') return `<span data-tip="${esc(smartFlags(v.flags))}">${tag(L('Fehler', 'error'), 'warn')}</span>`;
  if (v.state === 'ack') return `<span data-tip="${esc(L('In Unraid quittiert: ', 'Acknowledged in Unraid: ') + smartFlags(v.flags))}">${tag(L('quittiert', 'acknowledged'), 'info')}</span>`;
  return tag(L('gut', 'healthy'), 'ok');
};
const SMART_L = { realloc: 'Realloc.', pending: L('schwebend', 'pending'), offline_unc: L('unlesbar', 'unreadable'), uncorrect: L('unkorrigierbar', 'uncorrectable'), media_err: L('Medienfehler', 'media errors'), crc: 'CRC' };
const fmtDays = (d) => (d == null ? '–' : d < 60 ? L(`${n0(d)} Tage`, `${n0(d)} ${Math.round(d) === 1 ? 'day' : 'days'}`) : d < 730 ? L(`${n0(d / 30.4)} Monate`, `${n0(d / 30.4)} months`) : L(`${n1(d / 365, 1)} Jahre`, `${n1(d / 365, 1)} years`));
const BACKUP = {
  async help() {
    const box = $('#page [data-slot="bkhelp"]'); if (!box) return;
    if (box.innerHTML) { box.innerHTML = ''; return; }
    try {
      const r = await api('/api/backups');
      const url = `${srvOrigin()}/api/hb/${r.token}/NAME`;
      box.innerHTML = `<div class="bkhelp"><p>${L('Jedes Backup ruft nach dem Lauf diese Adresse auf – <b>NAME</b> durch einen eigenen Namen ersetzen (z. B. <code>appdata</code>). Die Adresse ist geheim, wie ein Passwort.', 'Every backup calls this address after it runs – replace <b>NAME</b> with a name of your own (e.g. <code>appdata</code>). Keep the address secret, like a password.')}</p>
        <div class="copyrow"><code id="bk-url">${esc(url)}</code><button class="btn small" data-act="bk:copy" data-t="bk-url">${L('Kopieren', 'Copy')}</button></div>
        <ul class="steps"><li><b>User Scripts</b> ${L('(nach dem Backup-Befehl)', '(after the backup command)')}: <code>curl -fsS -m 10 "${esc(url.replace('NAME', L('mein-backup', 'my-backup')))}"</code></li>
        <li>${L('<b>Appdata Backup (Plugin)</b>: die curl-Zeile in ein kleines Skript schreiben (z. B. <code>/boot/config/hb-appdata.sh</code>) und es als „Post-run script“ eintragen.', '<b>Appdata Backup (plugin)</b>: put the curl line in a small script (e.g. <code>/boot/config/hb-appdata.sh</code>) and enter it as “Post-run script”.')}</li>
        <li>${L('<b>Duplicacy (Web)</b>: beim Backup bzw. Zeitplan die Option <b>„Send report after completion“</b> einschalten und diese Adresse eintragen:', '<b>Duplicacy (Web)</b>: in the backup or schedule, turn on <b>“Send report after completion”</b> and enter this address:')}
          <div class="copyrow"><code id="bk-dup">${esc(url.replace('NAME', 'duplicacy'))}</code><button class="btn small" data-act="bk:copy" data-t="bk-dup">${L('Kopieren', 'Copy')}</button></div>
          ${L('NAS Pulse liest aus dem Bericht Erfolg oder Fehler, Anzahl Dateien, Grösse und Dauer und legt pro Ordner und Speicher automatisch einen Eintrag an (z. B. <code>appdata-b2</code>). Statt <code>duplicacy</code> geht auch ein eigener Name.', 'NAS Pulse reads success or failure, file count, size and duration from the report and automatically creates one entry per folder and storage (e.g. <code>appdata-b2</code>). You can use a name of your own instead of <code>duplicacy</code>.')}</li>
        <li>${L('<b>Duplicati</b>: Erweiterte Optionen → <code>send-http-url</code> = Adresse und <code>send-http-level</code> = <code>Success</code>, damit nur erfolgreiche Läufe zählen.', '<b>Duplicati</b>: Advanced options → <code>send-http-url</code> = address and <code>send-http-level</code> = <code>Success</code>, so only successful runs count.')}</li>
        <li>${L('<b>Fehler melden</b>: <code>?status=fail&amp;msg=Text</code> anhängen. <b>Seltene Backups</b>: <code>?days=7</code> anhängen.', '<b>Report failures</b>: append <code>?status=fail&amp;msg=Text</code>. <b>Infrequent backups</b>: append <code>?days=7</code>.')}</li></ul>
        <div class="muted small">${L(`Ohne eigenen Wert warnt NAS Pulse nach ${n1(r.max_days, r.max_days % 1 ? 1 : 0)} Tagen ohne Meldung (Einstellungen → Backups).`, `Unless set per backup, NAS Pulse warns after ${n1(r.max_days, r.max_days % 1 ? 1 : 0)} ${r.max_days === 1 ? 'day' : 'days'} without a check-in (Settings → Backups).`)}</div></div>`;
    } catch (e) { toast(e.message, true); }
  },
};

const unraidDocker = () => `http://${srvHost()}/Docker`;

/* ------------------------------------------------------------------ Strompreis (ElCom) */
const CUR = () => S.snap?.currency || '€';
const money = (v, d = 2) => `${n1(v, d)} ${CUR()}`;
const TARIFF = {
  st: null, timer: null, open: false,
  async load() { try { this.st = await api('/api/tariff'); } catch (e) { this.st = { error: e.message }; } this.render(); },
  render() {
    const box = $('#page [data-slot="tariff"]'); if (!box) return;
    const t = this.st || {}, m = t.municipality, c = t.current, nx = t.next, rp = (v) => `${n1(v, 2)} Rp.`;
    const searchBox = `<div class="t-search"><input type="text" id="t-q" placeholder="${L('Gemeinde oder PLZ, z. B. 8001 oder Zürich', 'Municipality or postcode, e.g. 8001 or Zürich')}" autocomplete="off" aria-label="${L('Gemeinde oder Postleitzahl suchen', 'Search municipality or postcode')}">
      <div class="t-hits" id="t-hits" role="listbox"></div></div>`;
    let h;
    if (t.active) {
      const parts = [[L('Energie', 'Energy'), c.energy, 'var(--c1)'], [L('Netznutzung', 'Grid usage'), c.gridusage, 'var(--c3)'], [L('Abgaben', 'Levies'), c.charge, 'var(--c4)'], [L('Netzzuschlag', 'Grid surcharge'), c.aidfee, 'var(--c5)']].filter((p) => p[1] != null);
      const diff = nx ? ((t.next_rp_incl - t.rp_incl) / t.rp_incl) * 100 : null;
      h = `<div class="t-grid">
        <div><p class="t-big">${n1(t.rp_incl, 2)}<small> Rp./kWh</small></p>
          <div class="muted small">${L(`inkl. ${n1(t.vat)} % MWST · Tarif ${t.year} · ${rp(c.total)} ohne MWST`, `incl. ${n1(t.vat)} % VAT · ${t.year} tariff · ${rp(c.total)} excl. VAT`)}</div>
          <div class="t-where"><b>${esc(m.name)}</b> (${esc(m.canton)}) · ${esc(c.operator_name)}</div>
          ${nx ? `<div class="t-next">${ico(diff <= 0 ? 'ok' : 'up')} ${L(`Ab 1.1.${nx.year}`, `From Jan 1, ${nx.year}`)}: <b>${n1(t.next_rp_incl, 2)} Rp./kWh</b> <span class="delta ${diff <= 0 ? 'good' : 'bad'}">${diff > 0 ? '+' : '−'}${n1(Math.abs(diff))} %</span> ${L('– wird automatisch übernommen.', '– applied automatically.')}</div>` : ''}
        </div>
        <div><div class="t-stack" role="img" aria-label="${L('Zusammensetzung des Preises', 'Price breakdown')}">${parts.map(([l, v, col]) => `<i style="flex:${v};background:${col}" title="${l}: ${rp(v)}"></i>`).join('')}</div>
          <div class="dlegend t-legend">${parts.map(([l, v, col]) => `<div><i style="background:${col}"></i><span>${l}</span><em>${rp(v)}</em></div>`).join('')}</div>
          <div class="muted small" style="margin-top:6px">${L('Beträge ohne MWST, Quelle: ElCom (strompreis.elcom.admin.ch)', 'Amounts excl. VAT, source: ElCom (strompreis.elcom.admin.ch)')}</div></div>
      </div>
      <div class="t-ctrl">
        <label>${L('Verbrauchsprofil', 'Consumption profile')} <select id="t-cat">${Object.entries(t.categories).map(([k, v]) => `<option value="${k}" ${k === t.category ? 'selected' : ''} title="${esc(v)}">${k} – ${esc(v.split('–')[0].trim())}</option>`).join('')}</select></label>
        ${t.operators.length > 1 ? `<label>${L('Netzbetreiber', 'Grid operator')} <select id="t-op">${t.operators.map((o) => `<option value="${esc(o.id)}" ${o.id === t.operator ? 'selected' : ''}>${esc(o.name)}</option>`).join('')}</select></label>` : ''}
        <button class="btn small" id="t-change" type="button">${L('Gemeinde ändern', 'Change municipality')}</button>
        <button class="btn small ghost" id="t-manual" type="button">${L('Festen Preis verwenden', 'Use a fixed price')}</button>
      </div>
      ${t.operators.length > 1 ? `<div class="muted small" style="margin-top:8px">${L('In dieser Gemeinde gibt es mehrere Netzbetreiber – wähle deinen (steht auf der Stromrechnung).', 'This municipality has several grid operators – pick yours (it’s on your electricity bill).')}</div>` : ''}
      ${this.open ? searchBox : ''}`;
    } else {
      h = `<p style="margin:0 0 4px">${L(`Gerechnet wird mit einem festen Preis von <b>${n1(t.manual_price ?? S.snap?.price_kwh ?? 0.3, 2)} ${esc(t.currency || CUR())}/kWh</b> – <a href="#settings">ändern</a>.`, `Costs use a fixed price of <b>${n1(t.manual_price ?? S.snap?.price_kwh ?? 0.3, 2)} ${esc(t.currency || CUR())}/kWh</b> – <a href="#settings">change</a>.`)}</p>
        <p class="muted small" style="margin:0 0 12px">${L('In der Schweiz holt NAS Pulse den Tarif deiner Gemeinde automatisch aus den offenen Daten der ElCom – inklusive MWST, und zum Jahreswechsel kommt der neue Tarif von selbst.', 'In Switzerland, NAS Pulse automatically fetches your municipality’s tariff from ElCom’s open data – including VAT, and the new tariff arrives on its own at the turn of the year.')}</p>
        ${m ? `<div class="muted small mb">${L(`Gewählt: ${esc(m.name)} (${esc(m.canton)}) – noch kein Tarif geladen.`, `Selected: ${esc(m.name)} (${esc(m.canton)}) – no tariff loaded yet.`)}</div>` : ''}${searchBox}`;
    }
    if (t.error) h += `<div class="t-err">${sevHtml('warn', true)} ${esc(t.error)}${t.active ? L(' – der zuletzt geladene Tarif gilt weiter.', ' – the last loaded tariff still applies.') : ''}</div>`;
    box.innerHTML = h;
    setSlot('ttag', t.active ? tag(L('automatisch · ElCom', 'automatic · ElCom'), 'ok') : tag(L('fester Wert', 'fixed value'), 'info'));
    if (this.open || !t.active) $('#t-q')?.focus({ preventScroll: true });
  },
  async search(q) {
    const hits = $('#t-hits'); if (!hits) return;
    if (q.trim().length < 2) { hits.innerHTML = ''; return; }
    hits.innerHTML = `<div class="muted small">${L('suche…', 'searching…')}</div>`;
    try {
      const r = await api(`/api/tariff/search?q=${encodeURIComponent(q.trim())}`);
      if ($('#t-q')?.value !== q) return;
      hits.innerHTML = r.length ? r.map((m) => `<button type="button" role="option" data-tmuni="${m.id}"><b>${esc(m.name)}</b> <span class="muted">${esc(m.canton)} · ${esc(m.plz.join(', '))}${m.plz.length >= 3 ? ' …' : ''}</span></button>`).join('')
        : `<div class="muted small">${L('Keine Gemeinde gefunden. Tipp: Postleitzahl eingeben.', 'No municipality found. Tip: enter a postcode.')}</div>`;
    } catch (e) { hits.innerHTML = `<div class="t-err">${esc(e.message)}</div>`; }
  },
  async set(body, msg) {
    const box = $('#page [data-slot="tariff"]');
    box?.classList.add('busy');
    try {
      this.st = await api('/api/tariff', { method: 'POST', body: { category: this.st?.category || 'H4', ...body } });
      if (S.snap) { S.snap.price_kwh = this.st.price_kwh; S.snap.currency = this.st.currency; }
      this.open = false; this.render();
      if (S.snap) PAGES[S.page].update(S.snap);
      toast(msg || (this.st.active ? L(`Strompreis: ${n1(this.st.rp_incl, 2)} Rp./kWh (${this.st.municipality.name})`, `Electricity price: ${n1(this.st.rp_incl, 2)} Rp./kWh (${this.st.municipality.name})`) : L('Fester Preis aktiv', 'Fixed price active')));
    } catch (e) { toast(e.message, true); } finally { box?.classList.remove('busy'); }
  },
  bind(root) {
    if (this.bound) return; // #page bleibt bestehen – Handler nur einmal anhängen
    this.bound = true;
    root.addEventListener('input', (e) => { if (e.target.id === 't-q') { clearTimeout(this.timer); this.timer = setTimeout(() => this.search(e.target.value), 250); } });
    root.addEventListener('keydown', (e) => { if (e.target.id === 't-q' && e.key === 'Enter') { e.preventDefault(); $('#t-hits [data-tmuni]')?.click(); } });
    root.addEventListener('change', (e) => {
      const m = this.st?.municipality; if (!m) return;
      if (e.target.id === 't-cat') this.set({ municipality_id: m.id, category: e.target.value });
      if (e.target.id === 't-op') this.set({ municipality_id: m.id, operator: e.target.value });
    });
    root.addEventListener('click', (e) => {
      const hit = e.target.closest('[data-tmuni]');
      if (hit) { this.set({ municipality_id: +hit.dataset.tmuni }); return; }
      if (e.target.closest('#t-change')) { this.open = !this.open; this.render(); }
      if (e.target.closest('#t-manual')) this.set({ municipality_id: null });
    });
  },
};

/* ------------------------------------------------------------------ Einstellungen */
const SETTINGS = {
  st: null,
  fields(group) { return (this.st?.fields || []).filter((f) => f.group === group); },
  show(v, f) { if (v == null) return ''; if (Array.isArray(v)) return v.join(', '); if (f.type === 'float') return String(+(+v).toFixed(4)); return String(v); },
  shown(v, f) {
    if (f.type === 'bool') return v ? L('an', 'on') : L('aus', 'off');
    if (f.type === 'select') return (f.options.find((o) => o[0] === v) || [, v])[1];
    const s = this.show(v, f); return s === '' ? L('leer', 'empty') : (f.secret && s.length > 24 ? s.slice(0, 22) + '…' : s);
  },
  field(f) {
    const id = `sf-${f.key}`;
    let inp;
    if (f.type === 'bool') {
      inp = `<span class="switch"><input type="checkbox" role="switch" id="${id}" name="${f.key}" ${f.value ? 'checked' : ''} ${f.locked ? 'disabled' : ''}><i></i></span>`;
    } else if (f.type === 'select') {
      inp = `<select id="${id}" name="${f.key}">${f.options.map((o) => `<option value="${esc(o[0])}" ${o[0] === f.value ? 'selected' : ''}>${esc(o[1])}</option>`).join('')}</select>`;
    } else {
      const num = f.type === 'float' || f.type === 'int';
      inp = `<input type="text" id="${id}" name="${f.key}" value="${esc(this.show(f.value, f))}" ${num ? 'inputmode="decimal"' : ''} autocomplete="off" spellcheck="false" ${f.type === 'url' ? 'placeholder="https://…"' : f.type === 'key' ? `placeholder="${L('API-Key einfügen', 'Paste API key')}"` : ''}>${f.unit ? `<span class="unit">${esc(f.unit)}</span>` : ''}`;
    }
    const meta = [];
    if (f.help) meta.push(esc(f.help));
    if (f.locked) meta.push(`<b>${esc(f.locked)}</b>`);
    else if (f.custom) meta.push(`Template: ${esc(this.shown(f.container, f))} <button type="button" class="linkbtn" data-reset="${f.key}">${L('zurücksetzen', 'reset')}</button>`);
    return `<div class="sf ${f.type === 'bool' ? 'sf-bool' : ''} ${['url', 'list', 'key'].includes(f.type) ? 'sf-wide' : ''}">
      <label class="sf-l" for="${id}">${esc(f.label)}${f.custom ? ` <span class="sf-tag">${L('angepasst', 'custom')}</span>` : ''}</label>
      <div class="sf-in">${inp}</div>${meta.length ? `<div class="sf-h">${meta.join(' · ')}</div>` : ''}<div class="sf-err" data-err="${f.key}"></div></div>`;
  },
  form(group, extra = '') {
    const fs = this.fields(group), onlyBool = fs.every((f) => f.type === 'bool');
    return `<form class="sform" data-group="${group}" novalidate><div class="sf-grid">${fs.map((f) => this.field(f)).join('')}</div>
      ${onlyBool && !extra ? '' : `<div class="sf-actions">${onlyBool ? '' : `<button class="btn small primary" type="submit" disabled>${L('Speichern', 'Save')}</button>`}${extra}<span class="sf-msg muted small" aria-live="polite"></span></div>`}</form>`;
  },
  renderGroup(group) {
    const box = $(`#page [data-slot="sg-${group}"]`); if (!box || !this.st) return;
    box.innerHTML = group === 'notify' ? this.form('notify', `<button class="btn small" type="button" data-ntest>${L('Testnachricht senden', 'Send test message')}</button><button class="btn small" type="button" data-act="rp:preview">${L('Wochenbericht ansehen', 'View weekly report')}</button><button class="btn small" type="button" data-act="rp:send">${L('Wochenbericht jetzt senden', 'Send weekly report now')}</button><button class="btn small" type="button" data-act="rp:mpreview">${L('Morgen-Bericht ansehen', 'View morning report')}</button><button class="btn small" type="button" data-act="rp:msend">${L('Morgen-Bericht jetzt senden', 'Send morning report now')}</button>`) + '<div data-slot="rp-prev"></div>'
      : group === 'strom' ? this.form('strom', `<button class="btn small" type="button" data-ptest>${L('Steckdose testen', 'Test smart plug')}</button>`)
      : group === 'modem' ? this.form('modem', `<button class="btn small" type="button" data-mtest>${L('Verbindung testen', 'Test connection')}</button>`)
      : group === 'unifi' ? this.form('unifi', `<button class="btn small" type="button" data-utest>${L('Verbindung testen', 'Test connection')}</button>`) : this.form(group);
  },
  renderPw() {
    const box = $('#page [data-slot="sg-pw"]'); if (!box || !this.st) return;
    const src = { ui: L('in NAS Pulse festgelegt', 'set in NAS Pulse'), env: L('aus dem Container-Setup (NP_PASSWORD)', 'from the container setup (NP_PASSWORD)'), generated: L('automatisch erzeugt – bitte ändern', 'auto-generated — please change it') }[this.st.password_source];
    box.innerHTML = this.st.demo ? `<div class="empty">${L('Im Demo-Modus nicht verfügbar.', 'Not available in demo mode.')}</div>` : `<form class="pwform" novalidate>
      <div class="muted small mb">${L('Aktuelles Passwort', 'Current password')}: ${esc(src)}</div>
      <div class="sf-grid"><div class="sf"><label class="sf-l" for="pw-cur">${L('Aktuelles Passwort', 'Current password')}</label><div class="sf-in"><input type="password" id="pw-cur" autocomplete="current-password"></div></div>
      <div class="sf"><label class="sf-l" for="pw-new">${L('Neues Passwort', 'New password')}</label><div class="sf-in"><input type="password" id="pw-new" autocomplete="new-password" minlength="8"></div><div class="sf-h">${L('mindestens 8 Zeichen', 'at least 8 characters')}</div></div>
      <div class="sf"><label class="sf-l" for="pw-rep">${L('Neues Passwort wiederholen', 'Repeat new password')}</label><div class="sf-in"><input type="password" id="pw-rep" autocomplete="new-password"></div></div></div>
      <div class="sf-actions"><button class="btn small primary" type="submit">${L('Passwort ändern', 'Change password')}</button><span class="sf-msg small" aria-live="polite"></span></div>
      <div class="muted small" style="margin-top:10px">${L('Passwort vergessen? Auf dem Server im Datenordner (Unraid: <code>/mnt/user/appdata/nas-pulse</code>, sonst z. B. <code>/opt/nas-pulse</code>) die Datei <code>password.json</code> löschen und den Container neu starten – dann gilt wieder das Passwort aus dem Template.',
        'Forgot your password? On the server, delete the file <code>password.json</code> in the data folder (Unraid: <code>/mnt/user/appdata/nas-pulse</code>, otherwise e.g. <code>/opt/nas-pulse</code>) and restart the container. The password from the container setup then applies again.')}</div></form>`;
  },
  renderAll() {
    ['ui', 'strom', 'modem', 'unifi', 'notify', 'backup', 'actions', 'alerts', 'history', 'internet', 'ups'].forEach((g) => this.renderGroup(g));
    if (S.scrollUnifi) { S.scrollUnifi = false; $('#sg-unifi-panel')?.scrollIntoView({ block: 'start', behavior: 'smooth' }); }
    this.renderPw();
    setSlot('sg-container', `<div class="kv"><div>Port</div><div>${esc(this.st.container.port)}</div><div>${L('Datenordner im Container', 'Data folder in the container')}</div><div>${esc(this.st.container.data_dir)}</div></div>
      <div class="muted small" style="margin-top:10px">${L('Port, Ordner und Zugriffe auf den Server (Docker, Sensoren, Protokolle) werden im Unraid-Template bzw. in der docker-compose.yml eingestellt. Alles andere hier gilt sofort und bleibt auch nach Updates erhalten.',
        'Port, folders and access to the server (Docker, sensors, logs) are set in the Unraid template or in docker-compose.yml. Everything else here applies immediately and is kept across updates.')}</div>`);
  },
  async load() {
    try { this.st = await api('/api/settings'); this.renderAll(); }
    catch (e) { setSlot('sg-strom', `<div class="t-err">${esc(e.message)}</div>`); }
  },
  dirty(form) {
    const btn = form.querySelector('button[type=submit]'); if (!btn || !form.dataset.group) return;
    const changed = this.fields(form.dataset.group).some((f) => { const el = form.elements[f.key]; return el && f.type !== 'bool' && el.value.trim() !== this.show(f.value, f); });
    btn.disabled = !changed;
    if (changed) form.querySelector('.sf-msg').textContent = L('Nicht gespeichert', 'Not saved');
    else form.querySelector('.sf-msg').textContent = '';
  },
  async save(group, changes) {
    const form = $(`#page .sform[data-group="${group}"]`);
    form?.classList.add('busy');
    try {
      const r = await api('/api/settings', { method: 'POST', body: { changes } });
      const errs = r.errors || {};
      this.st = r;
      if (group === 'strom' || 'price_kwh' in changes) TARIFF.load();
      if ('lang' in changes && !Object.keys(errs).length) { adoptLang(r.fields.find((f) => f.key === 'lang')?.value || ''); }
      const keep = {}; // fehlerhafte Eingaben stehen lassen, damit man sie korrigieren kann
      if (form) Object.keys(errs).forEach((k) => { if (form.elements[k]) keep[k] = form.elements[k].value; });
      this.renderGroup(group);
      const nf = $(`#page .sform[data-group="${group}"]`);
      Object.entries(errs).forEach(([k, msg]) => { if (keep[k] != null && nf.elements[k]) nf.elements[k].value = keep[k]; const el = nf.querySelector(`[data-err="${k}"]`); if (el) el.textContent = msg; });
      if (Object.keys(errs).length) { this.dirty(nf); toast(L('Nicht alles gespeichert – bitte Eingaben prüfen', 'Not everything was saved — please check your entries'), true); }
      else toast(L('Gespeichert – gilt ab sofort', 'Saved — applies immediately'));
    } catch (e) { toast(e.message, true); } finally { form?.classList.remove('busy'); }
  },
  bind(root) {
    if (this.bound) return;
    this.bound = true;
    root.addEventListener('input', (e) => { const f = e.target.closest('.sform'); if (f) { const er = f.querySelector(`[data-err="${e.target.name}"]`); if (er) er.textContent = ''; this.dirty(f); } });
    root.addEventListener('change', (e) => {
      const f = e.target.closest('.sform'); if (!f) return;
      if (e.target.type === 'checkbox') this.save(f.dataset.group, { [e.target.name]: e.target.checked });
      else if (e.target.tagName === 'SELECT') this.save(f.dataset.group, { [e.target.name]: e.target.value });
    });
    root.addEventListener('submit', async (e) => {
      const f = e.target.closest('.sform, .pwform'); if (!f) return;
      e.preventDefault();
      if (f.classList.contains('pwform')) return this.changePw(f);
      const changes = {};
      this.fields(f.dataset.group).forEach((fd) => { const el = f.elements[fd.key]; if (el && fd.type !== 'bool' && fd.type !== 'select' && el.value.trim() !== this.show(fd.value, fd)) changes[fd.key] = el.value.trim(); });
      if (Object.keys(changes).length) this.save(f.dataset.group, changes);
    });
    root.addEventListener('click', async (e) => {
      const r = e.target.closest('[data-reset]');
      if (r) { const f = r.closest('.sform'); this.save(f.dataset.group, { [r.dataset.reset]: null }); return; }
      const pt = e.target.closest('[data-ptest]');
      if (pt) {
        const f = pt.closest('.sform'), msg = f.querySelector('.sf-msg');
        pt.disabled = true; msg.textContent = L('verbinde…', 'connecting…');
        try {
          const r = await api('/api/settings/plug-test', { method: 'POST', body: { url: f.elements.plug_url.value.trim() } });
          msg.textContent = '';
          toast(L(`${r.kind}: ${n1(r.watts, 1)} W${r.kwh != null ? `, Zähler ${n1(r.kwh, 1)} kWh` : ''}. Jetzt speichern.`,
            `${r.kind}: ${n1(r.watts, 1)} W${r.kwh != null ? `, meter ${n1(r.kwh, 1)} kWh` : ''}. Now save.`));
        } catch (er) { msg.textContent = ''; toast(er.message, true); } finally { pt.disabled = false; }
        return;
      }
      const mt = e.target.closest('[data-mtest]');
      if (mt) {
        const f = mt.closest('.sform'), msg = f.querySelector('.sf-msg');
        mt.disabled = true; msg.textContent = L('verbinde…', 'connecting…');
        try {
          const r = await api('/api/settings/modem-test', { method: 'POST', body: { url: f.elements.modem_url.value.trim() } });
          msg.textContent = '';
          toast(L(`Verbunden: Signal ${n1(r.rx_dbm, 1)} dBm, Modul ${n0(r.temp_c)} °C, Firmware ${r.fw || '–'}. Jetzt speichern.`,
            `Connected: signal ${n1(r.rx_dbm, 1)} dBm, module ${n0(r.temp_c)} °C, firmware ${r.fw || '–'}. Now save.`));
        } catch (er) { msg.textContent = ''; toast(er.message, true); } finally { mt.disabled = false; }
        return;
      }
      const ut = e.target.closest('[data-utest]');
      if (ut) {
        const f = ut.closest('.sform'), msg = f.querySelector('.sf-msg'), el = f.elements;
        ut.disabled = true; msg.textContent = L('verbinde…', 'connecting…');
        try {
          const r = await api('/api/settings/unifi-test', { method: 'POST', body: { url: el.unifi_url.value.trim(), key: el.unifi_key.value.trim(), site: el.unifi_site.value.trim(), verify: el.unifi_tls_verify.checked } });
          msg.textContent = '';
          toast(L(`Verbunden: UniFi Network ${r.version || ''}, Site ${r.site}, ${r.devices} Geräte, ${r.clients} Clients${r.classic ? '' : ' (ohne Datenraten je Client)'}. Jetzt speichern.`,
            `Connected: UniFi Network ${r.version || ''}, site ${r.site}, ${r.devices} ${r.devices === 1 ? 'device' : 'devices'}, ${r.clients} ${r.clients === 1 ? 'client' : 'clients'}${r.classic ? '' : ' (no per-client data rates)'}. Now save.`));
        } catch (er) { msg.textContent = ''; toast(er.message, true); } finally { ut.disabled = false; }
        return;
      }
      const t = e.target.closest('[data-ntest]');
      if (t) {
        const f = t.closest('.sform'), msg = f.querySelector('.sf-msg');
        t.disabled = true; msg.textContent = L('sende…', 'sending…');
        try { await api('/api/settings/notify-test', { method: 'POST', body: { url: f.elements.notify_url.value.trim() } }); msg.textContent = ''; toast(L('Testnachricht gesendet – ist sie angekommen?', 'Test message sent — did it arrive?')); }
        catch (er) { msg.textContent = ''; toast(er.message, true); } finally { t.disabled = false; }
      }
    });
  },
  async changePw(f) {
    const cur = f.querySelector('#pw-cur').value, nw = f.querySelector('#pw-new').value, rep = f.querySelector('#pw-rep').value, msg = f.querySelector('.sf-msg');
    msg.className = 'sf-msg small bad-t';
    if (nw.length < 8) { msg.textContent = L('Das neue Passwort braucht mindestens 8 Zeichen.', 'The new password needs at least 8 characters.'); return; }
    if (nw !== rep) { msg.textContent = L('Die beiden neuen Passwörter sind nicht gleich.', 'The two new passwords don’t match.'); return; }
    msg.textContent = '';
    try {
      await api('/api/settings/password', { method: 'POST', body: { current: cur, new: nw } });
      toast(L('Passwort geändert. Andere Geräte müssen sich neu anmelden.', 'Password changed. Other devices need to sign in again.'));
      this.st.password_source = 'ui'; this.renderPw();
    } catch (e) { msg.textContent = e.message; }
  },
};

PAGES.settings = {
  title: L('Einstellungen', 'Settings'),
  sub: L('Alles, was nicht ins Container-Setup gehört – hier geändert gilt es sofort.', 'Everything that doesn’t belong in the container setup — changes here apply immediately.'),
  mount: () => `<div class="panel mb" id="srv-panel"><h2>${L('Server', 'Servers')} ${info(L('Weitere Server mit NAS Pulse einbinden, z. B. einen Offsite-Server über Tailscale. Umschalten oben links beim Namen.', 'Add more servers running NAS Pulse, e.g. an offsite server via Tailscale. Switch between them at the top left, next to the name.'))}</h2><div data-slot="sg-servers"><div class="empty">${L('lade…', 'loading…')}</div></div></div>
    <div class="panel mb"><div class="panel-h">${L('Strompreis', 'Electricity price')} ${info(L('Schweiz: Tarif deiner Gemeinde automatisch von der ElCom. Sonst gilt der feste Preis.', 'Switzerland: your municipality’s rate is fetched automatically from ElCom. Otherwise the fixed price applies.'))}<span class="right" data-slot="ttag"></span></div>
      <div data-slot="tariff" class="t-box"><div class="empty">${L('lade…', 'loading…')}</div></div><div class="sdiv"></div><div data-slot="sg-strom"></div></div>
    <div class="panel mb"><h2>Modem ${info(L('Sagemcom-Glasfasermodem (z. B. Fiber Box): Signalpegel, Temperatur und WAN-IP auf der Seite „Netzwerk“.', 'Sagemcom fiber modem (e.g. Fiber Box): signal level, temperature and WAN IP on the “Network” page.'))}</h2><div data-slot="sg-modem"><div class="empty">${L('lade…', 'loading…')}</div></div></div>
    <div class="panel mb" id="sg-unifi-panel"><h2>UniFi ${info(L('UDM, UDM Pro/SE, UCG oder Cloud Key: Geräte, Clients und Internet auf der Seite „UniFi-Netz“. NAS Pulse liest nur.', 'UDM, UDM Pro/SE, UCG or Cloud Key: devices, clients and internet on the “UniFi network” page. NAS Pulse only reads.'))}</h2><div data-slot="sg-unifi"><div class="empty">${L('lade…', 'loading…')}</div></div></div>
    <div class="grid g2 mb"><div class="panel"><h2>${L('Benachrichtigungen', 'Notifications')}</h2><div class="muted small mb">${L('Bei Warnungen (Temperatur, Ausfall, Sicherheit) eine Nachricht aufs Handy.', 'Get a message on your phone for warnings (temperature, outage, security).')}</div><div data-slot="sg-notify"><div class="empty">${L('lade…', 'loading…')}</div></div></div>
      <div class="panel"><h2>${L('Eingriffe', 'Actions')}</h2><div data-slot="sg-actions"><div class="empty">${L('lade…', 'loading…')}</div></div>
        <div class="sdiv"></div><h2>Backups ${info(L('Wie lange ein Backup ausbleiben darf, bevor NAS Pulse warnt. Einrichten unter Speicher → Backups.', 'How long a backup may be overdue before NAS Pulse warns. Set up under Storage → Backups.'))}</h2><div data-slot="sg-backup"><div class="empty">${L('lade…', 'loading…')}</div></div></div></div>
    <div class="panel mb"><h2>${L('Warnschwellen', 'Alert thresholds')}</h2><div data-slot="sg-alerts"><div class="empty">${L('lade…', 'loading…')}</div></div></div>
    <div class="grid g2 mb"><div class="panel"><h2>${L('Verlauf &amp; Aktualisierung', 'History &amp; refresh')}</h2><div data-slot="sg-history"><div class="empty">${L('lade…', 'loading…')}</div></div></div>
      <div class="panel"><h2>${L('Internet-Prüfung', 'Internet check')}</h2><div data-slot="sg-internet"><div class="empty">${L('lade…', 'loading…')}</div></div></div></div>
    <div class="grid g2 mb"><div class="panel"><h2>${L('Anmeldung', 'Sign-in')}</h2><div data-slot="sg-pw"><div class="empty">${L('lade…', 'loading…')}</div></div></div>
      <div class="panel"><h2>${L('USV', 'UPS')}</h2><div data-slot="sg-ups"><div class="empty">${L('lade…', 'loading…')}</div></div></div></div>
    <div class="grid g2"><div class="panel"><h2>Sprache · Language</h2><div data-slot="sg-ui"><div class="empty">${L('lade…', 'loading…')}</div></div></div>
      <div class="panel"><h2>${L('Nur im Container-Setup', 'Container setup only')}</h2><div data-slot="sg-container"></div></div></div>`,
  init() { TARIFF.open = false; TARIFF.bind($('#page')); SETTINGS.bind($('#page')); TARIFF.load(); SETTINGS.load(); SRVSET.edit = null; SRVSET.load(); },
  update() {},
};

PAGES.power = {
  title: L('Strom & Sensoren', 'Power & sensors'),
  sub: L('Verbrauch, Kosten, Temperaturen und Lüfter.', 'Consumption, costs, temperatures and fans.'),
  mount: () => `<div class="grid kpis" data-slot="pkpi"></div>
    <div class="panel mb"><div class="panel-h">${L('Stromkosten', 'Electricity costs')} ${info(L('Aus den gespeicherten Stundenwerten. Laufende Zeiträume: bisher angefallen, darunter die Hochrechnung bis zum Ende.', 'From the stored hourly values. Current periods: costs so far, with the projection to the end of the period below.'))}<span class="right"><a class="btn small" href="#stats">${ico('stats')} ${L('Auswertung', 'Statistics')}</a></span></div><div class="cost-grid" data-slot="costs"><div class="empty">${L('lade…', 'loading…')}</div></div><div class="muted small" data-slot="costnote"></div></div>
    <div class="panel mb"><div class="panel-h">${L('Strompreis', 'Electricity price')} ${info(L('Grundlage für alle Kosten in NAS Pulse. Schweiz: offizieller Tarif deiner Gemeinde von der ElCom.', 'The basis for all costs in NAS Pulse. Switzerland: your municipality’s official rate from ElCom.'))}<span class="right" data-slot="ttag"></span></div><div data-slot="tariff" class="t-box"><div class="empty">${L('lade…', 'loading…')}</div></div></div>
    <div class="grid g2 mb"><div class="panel"><h2>${L('Strom (10 min)', 'Power (10 min)')}</h2><canvas class="chart tall" id="ch-p-pw"></canvas>${legend([[L('CPU-Paket W', 'CPU package W'), COL.pkg], [L('Gesamt (USV) W', 'Total (UPS) W'), COL.ups]])}<div data-slot="zones"></div></div>
    <div class="panel"><h2>${L('Wer verbraucht wie viel Strom? (geschätzt)', 'Who uses how much power? (estimated)')}</h2><div data-slot="pgroups" data-hold data-grow></div></div></div>
    <div class="panel mb"><h2>${L('Temperaturen', 'Temperatures')}</h2><div data-slot="temps"></div></div>
    <div class="grid g2"><div class="panel"><div class="panel-h">${L('Lüfter', 'Fans')}<span class="right"><a class="small" href="#fans">${L('Steuern &amp; Regeln →', 'Control &amp; rules →')}</a></span></div><div data-slot="fans"></div></div><div class="panel"><h2>${L('Grafik (GPU / iGPU)', 'Graphics (GPU / iGPU)')}</h2><div data-slot="gpus"></div></div></div>`,
  init() { TARIFF.open = false; TARIFF.bind($('#page')); TARIFF.load(); this.costs(); S.timer = setInterval(() => this.costs(), 60000); },
  async costs() {
    try {
      const r = await api('/api/stats/summary');
      if (S.page !== 'power') return;
      const cur = r.currency || CUR(), m = (v) => (v == null ? '–' : `${n1(v, 2)} ${cur}`);
      const names = { day: L('Heute', 'Today'), week: L('Diese Woche', 'This week'), month: L('Diesen Monat', 'This month'), year: L('Dieses Jahr', 'This year') };
      setSlot('costs', ['day', 'week', 'month', 'year'].map((k) => { const x = r[k];
        return `<button type="button" class="cost" data-act="st:open" data-p="${k}"><span class="l">${names[k]}</span><b>${m(x.cost)}</b>
          <span class="s">${x.kwh != null ? n1(x.kwh, x.kwh < 10 ? 2 : 1) + ' kWh' : L('noch keine Daten', 'no data yet')}</span>
          ${x.forecast ? `<span class="s">${L('Hochrechnung', 'Projected')} ${m(x.forecast.cost)}</span>` : ''}</button>`; }).join(''));
      const src = r.year.source;
      setSlot('costnote', src === 'ups' ? (S.snap?.power?.total_src === 'plug' ? L('Gemessen von der Messsteckdose.', 'Measured by the smart plug.') : L('Gemessen von der USV.', 'Measured by the UPS.')) : src === 'pkg' ? (r.extra_w ? L(`Prozessor gemessen + ${n0(r.extra_w)} W restlicher Verbrauch (Einstellungen → Strompreis).`, `Processor measured + ${n0(r.extra_w)} W other consumption (Settings → Electricity price).`)
        : L('Nur der Prozessor ist gemessen – Platten, Mainboard und Netzteil fehlen. Unter Einstellungen → Strompreis „Restlicher Verbrauch“ eintragen, dann stimmen die Kosten besser.', 'Only the processor is measured — disks, motherboard and power supply are missing. Enter “Other consumption” under Settings → Electricity price for more accurate costs.')) : '');
    } catch (e) { console.warn(e); }
  },
  update(s) {
    const pw = s.power, ups = pw.ups, price = s.price_kwh || 0.3;
    const total = pw.total_w ?? pw.est_total_w;
    const k = [];
    k.push(`<div class="kpi"><div class="lbl">${L('Gesamtverbrauch', 'Total consumption')}</div><div class="val">${total != null ? n0(total) + '<small> W</small>' : '–'}</div><div class="sub">${pw.total_w != null ? (pw.total_src === 'plug' ? L(`gemessen von der Steckdose (${esc(pw.plug?.kind || '')})`, `measured by the smart plug (${esc(pw.plug?.kind || '')})`) : L('gemessen von der USV', 'measured by the UPS')) : total != null ? L(`geschätzt: CPU + ${n0(pw.extra_w)} W Rest`, `estimated: CPU + ${n0(pw.extra_w)} W other`) : L('nur mit USV messbar oder Rest unter Einstellungen → Strompreis eintragen', 'measurable only with a UPS, or enter other consumption under Settings → Electricity price')}</div></div>`);
    if (total != null) {
      k.push(`<div class="kpi"><div class="lbl">${L('Kosten / Tag', 'Costs / day')}</div><div class="val">${n1((total * 24) / 1000 * price, 2)}<small> ${CUR()}</small></div><div class="sub">${n1((total * 24) / 1000, 2)} kWh · ${money(price, 3)}/kWh</div></div>`);
      k.push(`<div class="kpi"><div class="lbl">${L('Kosten / Jahr', 'Costs / year')}</div><div class="val">${n0((total * 24 * 365) / 1000 * price)}<small> ${CUR()}</small></div><div class="sub">${L('bei gleichbleibender Last', 'at constant load')}</div></div>`);
    }
    k.push(`<div class="kpi"><div class="lbl">${L('CPU-Paket', 'CPU package')}</div><div class="val">${pw.cpu_package != null ? n1(pw.cpu_package) + '<small> W</small>' : '–'}</div><div class="sub">${pw.cpu_package != null ? L('Grundlast ', 'Baseline ') + n1(pw.baseline) + ' W' : pw.rapl_available ? L('RAPL nicht lesbar', 'RAPL not readable') : L('RAPL nicht verfügbar', 'RAPL not available')}</div></div>`);
    if (pw.plug) k.push(`<div class="kpi ${pw.plug.ok === false ? 'warn' : ''}"><div class="lbl">${L('Messsteckdose', 'Smart plug')}</div><div class="val">${pw.plug.ok ? n0(pw.plug.watts) + '<small> W</small>' : '–'}</div><div class="sub">${pw.plug.ok ? `${esc(pw.plug.kind)}${pw.plug.kwh != null ? ` · ${L('Zähler', 'meter')} ${n1(pw.plug.kwh, 1)} kWh` : ''}${ups ? L(' · USV hat Vorrang', ' · UPS takes priority') : ''}` : esc(pw.plug.error || L('nicht erreichbar', 'not reachable'))}</div></div>`);
    if (ups) k.push(`<div class="kpi ${ups.status && !/ONLINE|OL/.test(ups.status) ? 'crit' : ''}"><div class="lbl">${L('USV', 'UPS')} ${esc(ups.model || '')}</div><div class="val">${n0(ups.battery_pct)}<small> %</small></div><div class="sub">${L(`${esc(ups.status || '')} · ${n0(ups.runtime_min)} min Laufzeit · Last ${n0(ups.load_pct)} %`, `${esc(ups.status || '')} · ${n0(ups.runtime_min)} min runtime · load ${n0(ups.load_pct)} %`)}</div></div>`);
    setSlot('pkpi', k.join(''));
    const b = S.buf;
    chart('ch-p-pw', { span: 600, fmt: (v) => n0(v) + ' W' })?.set([{ label: L('CPU-Paket', 'CPU package'), color: COL.pkg, data: b.map((x) => [x.t, x.pkg]), fill: true }, { label: L('Gesamt', 'Total'), color: COL.ups, data: b.map((x) => [x.t, x.ups]) }]);
    setSlot('zones', pw.zones?.length ? `<div class="kv" style="margin-top:10px">${pw.zones.map((z) => `<div>RAPL ${esc(z.name)}</div><div>${n1(z.watts)} W</div>`).join('')}</div>` : '');
    const gs = sticky('pw', s.groups.filter((g) => (g.power_w || 0) >= 0.1), (g) => g.key, (g) => g.power_w);
    const maxw = Math.max(1, ...gs.map((g) => g.power_w));
    setSlot('pgroups', gs.length ? `<table><tbody>${gs.slice(0, 14).map((g) => `<tr class="${g._stale ? 'stale' : ''}"><td><div class="name">${avatar(g.name, g.icon, g.kind)}<b class="t">${esc(g.name)}</b></div></td>
      <td style="width:45%">${bar((g.power_w / maxw) * 100, 'accent')}</td><td class="r">≈ ${n1(g.power_w)} W</td><td class="r small muted">${money((g.power_w * 24) / 1000 * price)}${L('/Tag', '/day')}</td></tr>`).join('')}</tbody></table>
      <div class="muted small" style="margin-top:8px">${L(`Schätzung: Verbrauch des CPU-Pakets über der Grundlast (${n1(pw.baseline)} W), verteilt nach CPU-Anteil. Platten, Mainboard und Netzteil-Verluste sind nicht enthalten.`, `Estimate: CPU package consumption above the baseline (${n1(pw.baseline)} W), split by CPU share. Disks, motherboard and power supply losses are not included.`)}</div>`
      : `<div class="empty">${pw.cpu_package == null ? L('Ohne RAPL-Messung (Intel/AMD) keine Schätzung möglich.', 'No estimate possible without RAPL measurement (Intel/AMD).') : L('Kaum Last über der Grundlast.', 'Hardly any load above the baseline.')}</div>`);
    const chips = s.sensors.chips || [];
    setSlot('temps', chips.length ? chips.map((c) => `<div class="panel-h" style="margin-top:6px">${esc(c.chip)} <span class="muted small" style="text-transform:none">${esc({ cpu: L('Prozessor', 'Processor'), nvme: L('NVMe-SSD', 'NVMe SSD'), disk: L('Festplatte', 'Hard disk'), board: L('Mainboard', 'Motherboard'), gpu: L('Grafik', 'Graphics'), chipset: L('Chipsatz', 'Chipset') }[c.kind] || '')}</span></div>
      <div class="sensor-grid mb">${c.temps.map((t) => { const cr = t.crit || (c.kind === 'cpu' ? 100 : 85); return `<div class="sensor"><div class="l" title="${esc(t.label)}">${esc(t.label)}</div><div class="v ${tcls(t.temp, cr - 15, cr - 3)}">${n1(t.temp)} °C</div></div>`; }).join('')}</div>`).join('')
      : `<div class="empty">${L('Keine Temperatursensoren gefunden. Tipp: Plugin „Dynamix System Temperature“ installieren, damit die Sensor-Treiber geladen werden.', 'No temperature sensors found. Tip: install the “Dynamix System Temperature” plugin so the sensor drivers get loaded.')}</div>`);
    const fans = s.sensors.fans || [];
    setSlot('fans', fans.length ? `<div class="sensor-grid">${fans.map((f) => `<div class="sensor"><div class="l">${esc(f.label)} <span class="muted">${esc(f.chip)}</span></div><div class="v ${f.rpm === 0 ? 'muted' : ''}">${f.rpm ? n0(f.rpm) + L(' U/min', ' rpm') : L('steht', 'stopped')}</div></div>`).join('')}</div>` : `<div class="empty">${L('Keine Lüftersensoren gefunden.', 'No fan sensors found.')}</div>`);
    const gp = s.gpus || [];
    setSlot('gpus', gp.length ? gp.map((g) => `<div class="mb"><b>${esc(g.name)}</b><div class="cell-bar" style="margin:6px 0">${bar(g.util || 0)}<span class="num small">${g.util != null ? n0(g.util) + ' %' : '–'}${g.util_is_estimate ? L(' (aus Takt geschätzt)', ' (estimated from clock)') : ''}</span></div>
      <div class="kv">${g.mhz != null ? `<div>${L('Takt', 'Clock')}</div><div>${n0(g.mhz)} / ${n0(g.max_mhz)} MHz</div>` : ''}${g.temp != null ? `<div>${L('Temperatur', 'Temperature')}</div><div>${n0(g.temp)} °C</div>` : ''}${g.watts != null ? `<div>${L('Leistung', 'Power')}</div><div>${n1(g.watts)} W</div>` : ''}
      ${g.mem_total_mb ? `<div>VRAM</div><div>${n0(g.mem_used_mb)} / ${n0(g.mem_total_mb)} MB</div>` : ''}${g.procs?.length ? `<div>${L('Prozesse', 'Processes')}</div><div>${g.procs.map((p) => esc(p.name)).join(', ')}</div>` : ''}</div></div>`).join('')
      : `<div class="empty">${L('Keine GPU erkannt.', 'No GPU detected.')}</div>`);
  },
};

const PERIOD_TXT = { day: L('Tag', 'Day'), week: L('Woche', 'Week'), month: L('Monat', 'Month'), year: L('Jahr', 'Year') };
const SM = {
  cost: { l: L('Kosten', 'Costs'), v: (b) => b.cost, f: (v) => money(v, v < 1 ? 2 : v < 100 ? 2 : 0), ax: (v) => n1(v, v && v < 2 ? 2 : v < 10 ? 1 : 0) },
  kwh: { l: L('Energie', 'Energy'), v: (b) => b.kwh, f: (v) => `${n1(v, v < 10 ? 2 : 1)} kWh`, ax: (v) => n1(v, v && v < 2 ? 2 : v < 10 ? 1 : 0) + ' kWh' },
  cpu: { l: 'CPU', v: (b) => b.cpu, f: (v) => `${n1(v)} %`, ax: (v) => n0(v) + ' %' },
  temp: { l: L('Temperatur', 'Temperature'), v: (b) => b.temp_max, f: (v) => `${n0(v)} °C`, ax: (v) => n0(v) + ' °C' },
  net: { l: L('Daten', 'Data'), v: (b) => (b.rx == null ? null : (b.rx + b.tx) / 1e9), f: (v) => fmtD(v * 1e9), ax: (v) => n0(v) + ' GB' },
  up: { l: L('Internet-Ausfälle', 'Internet outages'), v: (b) => (b.up == null ? null : (1 - b.up / 100) * b.hours * 60), f: (v) => `${n0(v)} min`, ax: (v) => n0(v) + ' min' },
};
PAGES.stats = {
  title: L('Auswertung', 'Statistics'),
  sub: L('Verbrauch, Kosten und Last je Tag, Woche, Monat und Jahr – mit Vergleich zum Zeitraum davor.', 'Consumption, costs and load per day, week, month and year — compared with the previous period.'),
  mount: () => `<div class="panel mb"><div class="panel-h stat-nav">${seg('sp', Object.entries(PERIOD_TXT), S.statP)}
      <span class="right pager"><button class="btn small icon" data-act="st:prev" id="st-prev" aria-label="${L('Zeitraum davor', 'Previous period')}" data-tip="${L('Zeitraum davor', 'Previous period')}">${ico('chevl')}</button>
      <b data-slot="slabel">…</b><button class="btn small icon" data-act="st:next" id="st-next" aria-label="${L('Zeitraum danach', 'Next period')}" data-tip="${L('Zeitraum danach', 'Next period')}">${ico('chevr')}</button>
      <button class="btn small" data-act="st:today" id="st-today">${L('Aktuell', 'Current')}</button><a class="btn small icon" id="st-csv" download aria-label="${L('Als CSV herunterladen (Excel)', 'Download as CSV (Excel)')}" data-tip="${L('Als CSV herunterladen (Excel)', 'Download as CSV (Excel)')}">${ico('download')}</a></span></div>
      <div class="grid kpis" data-slot="skpi"></div><div class="muted small" data-slot="ssrc"></div></div>
    <div class="panel mb"><div class="panel-h"><span data-slot="stitle"></span><span class="right">${seg('sm', Object.entries(SM).map(([k, x]) => [k, x.l]), S.statM)}</span></div>
      <div data-slot="sbars"><div class="empty">${L('lade…', 'loading…')}</div></div></div>
    <div class="panel"><div class="panel-h">${L('Verbraucher im Zeitraum', 'Consumers in this period')} ${info(L('Durchschnittlicher Anteil an der gesamten CPU und geschätzter Mehrverbrauch an Strom (über der Grundlast des Prozessors).', 'Average share of total CPU and estimated additional power consumption (above the processor’s baseline).'))}</div><div data-slot="sgroups"></div></div>`,
  init() { this.d = null; this.load(); S.timer = setInterval(() => { if (this.d?.current) this.load(); }, 60000); },
  async load() {
    try {
      const r = await api(`/api/stats?period=${S.statP}${S.statD ? '&d=' + S.statD : ''}`);
      if (S.page !== 'stats') return;
      this.d = r; this.draw();
    } catch (e) { toast(e.message, true); }
  },
  draw() {
    const r = this.d; if (!r) return;
    const t = r.total, pv = r.prev || {}, cur = r.currency || CUR(), m = (v, d = 2) => (v == null ? '–' : `${n1(v, d)} ${cur}`);
    setSlot('slabel', esc(r.label));
    $('#st-prev').disabled = !r.prev_ok; $('#st-next').disabled = !r.next_ok; $('#st-today').disabled = r.current;
    $('#st-csv').href = apiPath(`/api/stats.csv?period=${r.period}&d=${r.date}`);
    // Vergleich: im laufenden Zeitraum die Hochrechnung mit dem ganzen Vorzeitraum vergleichen
    const vs = L(`gegenüber ${pv.label || 'davor'}`, `vs. ${pv.label || 'previous period'}`);
    // nur vergleichen, wenn der Zeitraum davor weitgehend gemessen ist (sonst z. B. „+2000 %“ im ersten Jahr)
    const pvOk = pv.cov != null && pv.cov >= 0.8;
    const rel = (a, b) => (a == null || !b || !pvOk ? null : ((a - b) / b) * 100);
    const dk = (a, b, unit = ' %') => delta(rel(a, b), unit, vs);
    const fc = r.forecast;
    const proj = L('Hochrechnung', 'Projected');
    const k = [];
    k.push(`<div class="kpi"><div class="lbl">${L('Kosten', 'Costs')}</div><div class="val">${t.cost != null ? n1(t.cost, t.cost < 100 ? 2 : 0) + `<small> ${esc(cur)}</small>` : '–'}</div><div class="sub">${fc ? `${proj} ${m(fc.cost)} ` : ''}${dk(fc ? fc.cost : t.cost, pv.cost)}</div></div>`);
    k.push(`<div class="kpi"><div class="lbl">${L('Energie', 'Energy')}</div><div class="val">${t.kwh != null ? n1(t.kwh, t.kwh < 10 ? 2 : 1) + '<small> kWh</small>' : '–'}</div><div class="sub">${fc ? `${proj} ${n1(fc.kwh, 1)} kWh ` : ''}${dk(fc ? fc.kwh : t.kwh, pv.kwh)}</div></div>`);
    k.push(`<div class="kpi"><div class="lbl">${L('Ø Leistung', 'Avg. power')}</div><div class="val">${t.w_avg != null ? n0(t.w_avg) + '<small> W</small>' : '–'}</div><div class="sub">${r.price_avg ? `${L('Ø', 'Avg.')} ${n1(r.price_avg * 100, 2)} ${cur === 'CHF' ? 'Rp.' : 'ct'}/kWh` : ''}</div></div>`);
    k.push(`<div class="kpi"><div class="lbl">${L('CPU Ø', 'CPU avg.')}</div><div class="val">${t.cpu != null ? n1(t.cpu) + '<small> %</small>' : '–'}</div><div class="sub">${t.cpu_max != null ? `${L('Spitze', 'Peak')} ${n0(t.cpu_max)} % ` : ''}${delta(pvOk && t.cpu != null && pv.cpu != null ? t.cpu - pv.cpu : null, L(' Pkt', ' pts'), vs)}</div></div>`);
    k.push(`<div class="kpi"><div class="lbl">${L('CPU-Temperatur', 'CPU temperature')}</div><div class="val">${t.temp != null ? n0(t.temp) + `<small> °C ${L('Ø', 'avg.')}</small>` : '–'}</div><div class="sub">${t.temp_max != null ? `max ${n0(t.temp_max)} °C` : ''}</div></div>`);
    k.push(`<div class="kpi"><div class="lbl">${L('Daten', 'Data')}</div><div class="val">${t.rx != null ? fmtD(t.rx).replace(/ (\S+)$/, '<small> $1 ↓</small>') : '–'}</div><div class="sub">${t.tx != null ? L(`↑ ${fmtD(t.tx)} gesendet`, `↑ ${fmtD(t.tx)} sent`) : ''}</div></div>`);
    const down = t.up != null ? (1 - t.up / 100) * t.hours * 60 : null;
    k.push(`<div class="kpi"><div class="lbl">Internet</div><div class="val">${t.up != null ? n1(t.up, t.up >= 99.95 ? 2 : 1) + '<small> % online</small>' : '–'}</div><div class="sub">${down != null ? (down >= 1 ? L(`≈ ${fmtDur(down * 60)} Ausfall`, `≈ ${fmtDur(down * 60)} down`) : L('keine Ausfälle', 'no outages')) : ''}${t.ms != null ? ` · ${L('Ø', 'avg.')} ${n0(t.ms)} ms` : ''}</div></div>`);
    setSlot('skpi', k.join(''));
    const src = r.source === 'ups' ? (r.meter === 'plug' ? L('Strom gemessen von der Messsteckdose.', 'Power measured by the smart plug.') : L('Strom gemessen von der USV.', 'Power measured by the UPS.')) : r.source === 'pkg' ? (r.extra_w ? L(`Strom: Prozessor gemessen + ${n0(r.extra_w)} W restlicher Verbrauch.`, `Power: processor measured + ${n0(r.extra_w)} W other consumption.`) : L('Strom: nur der Prozessor – für realistische Kosten unter Einstellungen → Strompreis den restlichen Verbrauch eintragen.', 'Power: processor only — for realistic costs, enter the other consumption under Settings → Electricity price.')) : L('Für diesen Zeitraum gibt es keine Strom-Messung.', 'There is no power measurement for this period.');
    const cov = t.cov != null && t.span_h > 0 ? L(`Messwerte für ${n0(t.cov * 100)} % der Zeit.`, `Readings for ${n0(t.cov * 100)} % of the time.`) : L('Noch keine Messwerte in diesem Zeitraum.', 'No readings in this period yet.');
    const since = r.first_ts && r.first_ts > r.start ? L(` Aufzeichnung seit ${new Date(r.first_ts * 1000).toLocaleDateString(LOC)}.`, ` Recording since ${new Date(r.first_ts * 1000).toLocaleDateString(LOC)}.`) : '';
    setSlot('ssrc', `${cov}${since} ${src}`);

    // Säulen je Stunde / Tag / Monat
    const M = SM[S.statM] || SM.cost, n = r.buckets.length;
    setSlot('stitle', L(`${M.l} je ${{ day: 'Stunde', week: 'Tag', month: 'Tag', year: 'Monat' }[r.period]}`, `${M.l} per ${{ day: 'hour', week: 'day', month: 'day', year: 'month' }[r.period]}`));
    const nowI = r.buckets.findIndex((b) => b.start <= now() && now() < b.end);
    const cols = r.buckets.map((b, i) => {
      const v = b.future ? null : M.v(b);
      const show = r.period === 'day' ? i % 3 === 0 : r.period === 'month' ? i === 0 || (i + 1) % 5 === 0 : true;
      const rows = b.future ? [['', L('kommt noch', 'still to come')]] : b.hours ? [
        [L('Kosten', 'Costs'), m(b.cost)], [L('Energie', 'Energy'), b.kwh != null ? `${n1(b.kwh, 2)} kWh` : '–'], [L('Ø Leistung', 'Avg. power'), b.w_avg != null ? `${n0(b.w_avg)} W` : '–'],
        [L('CPU Ø / max', 'CPU avg. / max'), b.cpu != null ? `${n0(b.cpu)} / ${n0(b.cpu_max)} %` : '–'], [L('Temp Ø / max', 'Temp avg. / max'), b.temp != null ? `${n0(b.temp)} / ${n0(b.temp_max)} °C` : '–'],
        [L('Daten ↓ / ↑', 'Data ↓ / ↑'), b.rx != null ? `${fmtD(b.rx)} / ${fmtD(b.tx)}` : '–'], ['Internet', b.up != null ? `${n1(b.up, 1)} % online` : '–'],
        ...(b.cov != null && b.cov < 0.95 ? [[L('gemessen', 'measured'), L(`${n0(b.cov * 100)} % der Zeit`, `${n0(b.cov * 100)} % of the time`)]] : [])] : [[L('Daten', 'Data'), L('keine', 'none')]];
      return { v, label: show ? b.short : '', aria: `${b.label}: ${v == null ? L('keine Daten', 'no data') : M.f(v)}`,
        tip: `<p><span>${esc(b.label)}</span>${i === nowI ? `<em class="tag" style="background:rgba(255,255,255,.2);color:inherit">${L('läuft', 'in progress')}</em>` : ''}</p><dl>${rows.map(([a, x]) => `<div><dt>${a}</dt><dd>${x}</dd></div>`).join('')}</dl>` };
    });
    const vals = cols.map((c) => c.v).filter((v) => v != null);
    const box = $('#page [data-slot="sbars"]');
    if (!vals.length) { box._n = null; box.innerHTML = `<div class="empty">${L('Für diesen Zeitraum gibt es noch keine Messwerte.', 'There are no readings for this period yet.')}</div>`; }
    else {
      const avg = vals.reduce((a, b) => a + b, 0) / vals.length;
      const pin = nowI >= 0 ? nowI : cols.map((c) => c.v != null).lastIndexOf(true);
      const key = `${r.period}:${r.date}`;
      if (box._n === n && box._pk !== key) { box._pinned = null; box._shown = pin; box.classList.add('hb-idle'); }
      box._pk = key;
      hbars(box, cols, { max: niceMax(Math.max(...vals) * 1.08 || 1), avg, avgLabel: `${L('Ø', 'Avg.')} ${M.f(avg)}`, fmtAxis: M.ax, pin });
    }

    // Verbraucher
    const gs = r.groups || [];
    const maxc = Math.max(0.01, ...gs.map((g) => g.cpu));
    setSlot('sgroups', gs.length ? `<div class="tbl-wrap"><table><thead><tr><th>${L('Verbraucher', 'Consumer')}</th><th>${L('CPU Ø', 'CPU avg.')}</th><th class="r">${L('Spitze', 'Peak')}</th><th class="r">${L('Strom*', 'Power*')}</th><th class="r">${L('Kosten*', 'Costs*')}</th></tr></thead><tbody>
      ${gs.map((g) => `<tr><td><div class="name">${avatar(g.name, (S.snap?.containers || []).find((c) => c.name === g.name)?.icon, (S.snap?.containers || []).some((c) => c.name === g.name) ? 'container' : 'system')}<b class="t">${esc(g.name)}</b></div></td>
        <td><div class="cell-bar">${bar((g.cpu / maxc) * 100, 'accent')}<span class="num small" style="min-width:60px">${n1(g.cpu, 2)} %</span></div></td><td class="r">${n0(g.cpu_max)} %</td>
        <td class="r">${g.kwh ? n1(g.kwh, g.kwh < 10 ? 2 : 1) + ' kWh' : '–'}</td><td class="r">${g.kwh ? m(g.cost) : '–'}</td></tr>`).join('')}</tbody></table></div>
      <div class="muted small" style="margin-top:6px">${L('* geschätzter Mehrverbrauch des Prozessors durch diesen Verbraucher – Grundlast, Platten und Mainboard sind nicht aufgeteilt.', '* estimated additional processor consumption caused by this consumer — baseline, disks and motherboard are not split up.')}</div>`
      : `<div class="empty">${L('Keine Verbraucher-Daten in diesem Zeitraum.', 'No consumer data in this period.')}</div>`);
  },
  update() {},
};

PAGES.security = {
  title: L('Sicherheit', 'Security'),
  sub: L('Offene Türen, schwache Einstellungen und der Zustand der Hardware.', 'Exposed services, weak settings and the state of your hardware.'),
  mount: () => `<div class="grid g3 mb">
      <div class="panel"><div class="panel-h">${L('Sicherheit', 'Security')} ${info(L('Ports, Logins, Freigaben, Container-Rechte. 100 = keine Befunde.', 'Ports, logins, shares, container permissions. 100 = no findings.'))}<span class="right" data-slot="stag"></span></div><div data-slot="g-sec"></div><div class="muted small" style="text-align:center;margin-top:10px" data-slot="schk"></div></div>
      <div class="panel"><div class="panel-h">${L('Gesundheit', 'Health')} ${info(L('Platten, Temperaturen, Parität und Container.', 'Disks, temperatures, parity and containers.'))}<span class="right" data-slot="htag"></span></div><div data-slot="g-health"></div></div>
      <div class="panel"><div class="panel-h">${L('Befunde', 'Findings')}</div><div data-slot="scores"></div></div></div>
    <div class="grid g2"><div class="panel"><div class="panel-h">${L('Sicherheit', 'Security')} <span class="right"><button class="btn small" data-act="sec:rescan">${L('Jetzt prüfen', 'Check now')}</button></span></div><div data-slot="fsec"></div></div>
    <div class="panel"><h2>${L('Gesundheit (Platten, Temperaturen, Container)', 'Health (disks, temperatures, containers)')}</h2><div data-slot="fhealth"></div></div></div>`,
  update(s) {
    const sec = s.security || {}, f = sec.findings || [];
    gauge($('#page [data-slot="g-sec"]'), sec.score, 'sec'); gauge($('#page [data-slot="g-health"]'), sec.health_score, 'health');
    setSlot('stag', scoreTag(sec.score)); setSlot('htag', scoreTag(sec.health_score)); setSlot('schk', L(`zuletzt geprüft ${ago(sec.checked_ts)}`, `last checked ${ago(sec.checked_ts)}`));
    const cnt = (sv) => f.filter((x) => x.severity === sv).length;
    setSlot('scores', `<div class="status-list" style="margin-top:0">
      <a href="#security"><span class="ic crit">${ico('xc')}</span><span>${L('Kritisch<small>sofort ansehen</small>', 'Critical<small>look at this now</small>')}</span><em>${cnt('crit')}</em></a>
      <a href="#security"><span class="ic warn">${ico('warn')}</span><span>${L('Warnungen<small>sollte man beheben</small>', 'Warnings<small>should be fixed</small>')}</span><em>${cnt('warn')}</em></a>
      <a href="#security"><span class="ic">${ico('info')}</span><span>${L('Hinweise<small>zur Info</small>', 'Notes<small>for your information</small>')}</span><em>${cnt('info')}</em></a></div>`);
    const list = (cat) => { const xs = f.filter((x) => x.category === cat); return xs.length ? xs.map((x) => `<div class="finding"><span class="ic">${sevHtml(x.severity, true)}</span><b>${esc(x.title)}</b>
      ${x.detail ? `<div class="dt">${esc(x.detail)}</div>` : ''}${x.fix ? `<div class="fx">→ ${esc(x.fix)}</div>` : ''}</div>`).join('') : `<div class="empty">${L('Keine Befunde – alles in Ordnung.', 'No findings — all good.')}</div>`; };
    setSlot('fsec', list('security'));
    setSlot('fhealth', list('health'));
  },
};

PAGES.history = {
  title: L('Verlauf & Protokoll', 'History & log'),
  sub: L('Wie es war – und was passiert ist.', 'How things were — and what happened.'),
  mount: () => `<div class="panel mb"><div class="panel-h">${L('Verlauf', 'History')} <span class="right">${seg('range', [[3600, '1 h'], [6 * 3600, '6 h'], [86400, '24 h'], [3 * 86400, L('3 Tage', '3 days')], [7 * 86400, L('7 Tage', '7 days')]], S.histRange)}</span></div>
    <div class="grid g2 hcharts">
      <figure class="hchart"><figcaption><b>${L('Auslastung', 'Load')}</b>${legend([['CPU', COL.cpu], ['IO-Wait', COL.io], ['RAM', COL.mem]])}</figcaption><canvas class="chart" id="ch-h-cpu"></canvas></figure>
      <figure class="hchart"><figcaption><b>${L('CPU-Temperatur', 'CPU temperature')}</b>${legend([[L('Durchschnitt', 'Average'), COL.temp], [L('Spitze', 'Peak'), COL.temp2]])}</figcaption><canvas class="chart" id="ch-h-temp"></canvas></figure>
      <figure class="hchart"><figcaption><b>${L('Stromverbrauch', 'Power consumption')}</b>${legend([[L('Prozessor', 'Processor'), COL.pkg], [L('Gesamt (gemessen)', 'Total (measured)'), COL.ups]])}</figcaption><canvas class="chart" id="ch-h-pw"></canvas></figure>
      <figure class="hchart"><figcaption><b>${L('Netzwerk (Server)', 'Network (server)')}</b>${legend([[L('Empfangen', 'Received'), COL.rx], [L('Gesendet', 'Sent'), COL.tx]])}</figcaption><canvas class="chart" id="ch-h-net"></canvas></figure>
      <figure class="hchart"><figcaption><b>${L('Internet-Latenz', 'Internet latency')}</b>${legend([['Ping in ms', COL.lat]])}</figcaption><canvas class="chart" id="ch-h-inet"></canvas></figure>
      <figure class="hchart"><figcaption><b>${L('CPU je Verbraucher', 'CPU per consumer')}</b><span data-slot="hgl"></span></figcaption><canvas class="chart" id="ch-h-grp"></canvas></figure>
    </div></div>
    <div class="grid g2 hlists"><div class="panel"><div class="panel-h">${L('Top-Verbraucher im Zeitraum', 'Top consumers in this period')}<span class="right muted small" data-slot="topn"></span></div><div class="scrollbox" data-slot="top"></div></div>
    <div class="panel"><div class="panel-h">${L('Ereignisse & Eingriffe', 'Events & actions')} <span class="right"><select id="ev-cat">
      ${[['', L('Alle', 'All')], ['alert', L('Alarme', 'Alerts')], ['audit', L('Eingriffe & Logins', 'Actions & logins')], ['container', L('Container', 'Containers')], ['internet', 'Internet'], ['security', L('Sicherheit', 'Security')], ['system', 'System']].map(([v, l]) => `<option value="${v}" ${S.evCat === v ? 'selected' : ''}>${l}</option>`).join('')}
    </select></span></div><div class="scrollbox" data-slot="events"></div></div></div>`,
  init() {
    $('#ev-cat').addEventListener('change', (e) => { S.evCat = e.target.value; PAGES.history.load(); });
    this.load();
    S.timer = setInterval(() => this.load(), 30000);
  },
  async load() {
    const r = S.histRange;
    try {
      const [h, top, ev] = await Promise.all([
        api(`/api/history?keys=cpu,iowait,mem,cpu_temp,pkg_w,ups_w,net_rx,net_tx,inet_ms&range=${r}`),
        api(`/api/top?range=${r}`), api(`/api/events?limit=150${S.evCat ? '&category=' + S.evCat : ''}`)]);
      if (S.page !== 'history') return;
      // Schwelle aus der tatsächlichen Bucket-Grösse: „Messwert speichern alle" kann bis 300 s betragen
      const gap = Math.max(180, (h.bucket || 0) * 3);
      const sr = (k, i = 1) => (h.series[k] || []).map((p) => [p[0], p[i]]);
      const o = (fmt, max) => ({ gap, fmt, max });
      chart('ch-h-cpu', o(n0, 100))?.set([{ label: 'CPU %', color: COL.cpu, data: sr('cpu'), fill: true }, { label: 'IO-Wait %', color: COL.io, data: sr('iowait') }, { label: 'RAM %', color: COL.mem, data: sr('mem') }]);
      const temps = [{ label: 'CPU °C', color: COL.temp, data: sr('cpu_temp') }, { label: 'CPU max °C', color: COL.temp2, data: sr('cpu_temp', 2) }];
      chart('ch-h-temp', o((v) => n0(v) + ' °C'))?.set(temps);
      chart('ch-h-pw', o((v) => n0(v) + ' W'))?.set([{ label: L('CPU-Paket', 'CPU package'), color: COL.pkg, data: sr('pkg_w'), fill: true }, { label: L('Gesamt', 'Total'), color: COL.ups, data: sr('ups_w') }]);
      chart('ch-h-net', o((v) => fmtBits(v).replace('/s', '')))?.set([{ label: '↓', color: COL.rx, data: sr('net_rx'), fill: true }, { label: '↑', color: COL.tx, data: sr('net_tx') }]);
      chart('ch-h-inet', o((v) => n0(v) + ' ms'))?.set([{ label: L('Latenz', 'Latency'), color: COL.lat, data: sr('inet_ms') }]);
      const items = top.items || [];
      const top5 = items.filter((x) => x.cpu_avg > 0).sort((a, b) => b.cpu_avg - a.cpu_avg).slice(0, 5);
      if (top5.length) {
        const gh = await api(`/api/history?keys=${top5.map((x) => encodeURIComponent('g_cpu:' + x.name)).join(',')}&range=${r}`);
        const grid = (h.series.cpu || []).map((p) => p[0]);
        const dense = (ser) => { const m = new Map(ser.map((p) => [p[0], p[1]])); return grid.map((t) => [t, m.get(t) ?? 0]); };
        chart('ch-h-grp', o((v) => n1(v) + ' %'))?.set(top5.map((x, i) => ({ label: x.name, color: PAL[i], data: dense(gh.series['g_cpu:' + x.name] || []) })));
        setSlot('hgl', legend(top5.map((x, i) => [x.name, PAL[i]])));
      } else { chart('ch-h-grp', o(n1))?.set([]); setSlot('hgl', ''); }
      setSlot('topn', items.length ? L(`${items.length} Verbraucher`, `${items.length} ${items.length === 1 ? 'consumer' : 'consumers'}`) : '');
      setSlot('top', items.length ? `<table><thead><tr><th>${L('Verbraucher', 'Consumer')}</th><th class="r">${L('CPU Ø', 'CPU avg.')}</th><th class="r">CPU max</th><th class="r">${L('Energie*', 'Energy*')}</th><th class="r">${L('Kosten*', 'Costs*')}</th></tr></thead><tbody>
        ${items.map((x) => `<tr><td><b>${esc(x.name)}</b></td><td class="r">${n1(x.cpu_avg, 2)} %</td><td class="r">${n1(x.cpu_max)} %</td><td class="r">${x.wh ? n1(x.wh) + ' Wh' : '–'}</td><td class="r">${x.wh ? n1((x.wh / 1000) * top.price_kwh, 2) + ' ' + (top.currency || CUR()) : '–'}</td></tr>`).join('')}</tbody></table>
        <div class="muted small" style="margin-top:6px">${L('* geschätzter Mehrverbrauch des CPU-Pakets durch diesen Verbraucher.', '* estimated additional CPU package consumption caused by this consumer.')}</div>` : `<div class="empty">${L('Noch keine Verlaufsdaten – kommt nach ein paar Minuten.', 'No history data yet — it will appear after a few minutes.')}</div>`);
      setSlot('events', ev.length ? `<table class="evtbl"><tbody>${ev.map((e) => `<tr><td class="small muted" style="white-space:nowrap">${fmtTime(e.ts)}</td><td>${sevHtml(SEV_IC[e.level] ? e.level : 'info', true)}</td><td>${tag(e.category)}</td><td>${esc(e.message)}</td></tr>`).join('')}</tbody></table>` : `<div class="empty">${L('Keine Ereignisse', 'No events')}</div>`);
    } catch (e) { toast(e.message, true); }
  },
  update() {},
};

/* ------------------------------------------------------------------ Lüfter & Regeln */
const OPS_T = { '>': L('über', 'above'), '>=': L('ab', 'at least'), '<': L('unter', 'below'), '<=': L('bis', 'at most'), '==': L('gleich', 'equal to'), '!=': L('nicht', 'not') };
const CT_T = { pause: L('pausieren', 'pause'), unpause: L('fortsetzen', 'resume'), stop: L('stoppen', 'stop'), start: L('starten', 'start'), restart: L('neu starten', 'restart') };
const ACT_T = [['none', L('nichts tun', 'do nothing')], ['fan', L('Lüfter fest auf …', 'Set fans to …')], ['curve', L('Lüfter nach Kurve', 'Fans follow curve')], ['notify', L('Nachricht senden', 'Send message')], ['container', L('Container …', 'Container …')]];
const RULE_TPL = {
  curve: () => ({ name: L('Platten-Kurve', 'Disk curve'), conds: [], then: { type: 'curve', fans: ['*'], m: 'hdd_max', lo: 35, hi: 45, plo: 30, phi: 100 }, else: { type: 'none' }, hold: 0 }),
  parity: () => ({ name: L('Paritätsprüfung', 'Parity check'), conds: [{ m: 'parity', op: '==', v: 1 }], then: { type: 'fan', fans: ['*'], pct: 70 }, else: { type: 'none' }, hold: 0 }),
  hot: () => ({ name: L('Bei Hitze Container pausieren', 'Pause container when hot'), conds: [{ m: 'hdd_max', op: '>=', v: 48 }], then: { type: 'container', name: FANS.d?.containers?.[0] || '', action: 'pause' }, else: { type: 'container', name: FANS.d?.containers?.[0] || '', action: 'unpause' }, hold: 120 }),
  ssd: () => ({ name: L('SSD wird heiss', 'SSD getting hot'), conds: [{ m: 'ssd_max', op: '>', v: 60 }], then: { type: 'notify', text: L('SSD über 60 °C', 'SSD above 60 °C') }, else: { type: 'none' }, hold: 60 }),
  quiet: () => ({ name: L('Leise, wenn alle Platten schlafen', 'Quiet when all disks are asleep'), conds: [{ m: 'spinning', op: '==', v: 0 }, { m: 'cpu_temp', op: '<', v: 60 }], then: { type: 'fan', fans: ['*'], pct: 25 }, else: { type: 'none' }, hold: 300 }),
};
const FANS = {
  d: null, edit: null, idx: null,
  met(k) { return (this.d?.metrics || []).find((m) => m.key === k) || { key: k, label: k, unit: '', kind: k.startsWith('disk:') ? 'temp' : 'num' }; },
  fname(id) { if (id === '*') return L('alle gesteuerten Lüfter', 'all controlled fans'); const f = (this.d?.state.fans || []).find((x) => x.id === id); return f ? (f.name || f.label) : id; },
  val(m, v) { if (v == null) return '–'; if (m.kind === 'bool') return v ? L('ja', 'yes') : L('nein', 'no'); if (m.key === 'hour') return L(`${n0(v)} Uhr`, `${n0(v)}:00`); return `${n1(v, v % 1 ? 1 : 0)}${m.unit ? ' ' + m.unit : ''}`; },
  cond(c) { const m = this.met(c.m); if (m.kind === 'bool') return (c.op === '==') === !!c.v ? m.label : L(`nicht: ${m.label}`, `not: ${m.label}`); return `${m.label} ${OPS_T[c.op]} ${this.val(m, c.v)}`; },
  act(a) {
    if (!a || a.type === 'none') return `<span class="muted">${L('nichts', 'nothing')}</span>`;
    const fl = (a.fans || []).map((f) => esc(this.fname(f))).join(', ');
    if (a.type === 'fan') return L(`<b>${fl}</b> auf ${n0(a.pct)} %`, `<b>${fl}</b> to ${n0(a.pct)} %`);
    if (a.type === 'curve') { const m = this.met(a.m); return L(`<b>${fl}</b> nach ${esc(m.label)}: ${esc(this.val(m, a.lo))} → ${n0(a.plo)} %, ${esc(this.val(m, a.hi))} → ${n0(a.phi)} %`, `<b>${fl}</b> by ${esc(m.label)}: ${esc(this.val(m, a.lo))} → ${n0(a.plo)} %, ${esc(this.val(m, a.hi))} → ${n0(a.phi)} %`); }
    if (a.type === 'notify') return L(`Nachricht „${esc(a.text)}“`, `Message “${esc(a.text)}”`);
    return L(`Container <b>${esc(a.name)}</b> ${CT_T[a.action] || esc(a.action)}`, `${CT_T[a.action] || esc(a.action)} container <b>${esc(a.name)}</b>`);
  },
};

PAGES.fans = {
  title: L('Lüfter & Regeln', 'Fans & rules'),
  sub: L('Drehzahlen, Steuerung nach Temperatur und eigene Wenn-dann-Regeln.', 'Fan speeds, temperature-based control and your own if-then rules.'),
  mount: () => `<div id="fanpage"><div data-slot="fstat"></div>
    <div class="panel mb"><div class="panel-h">${L('Lüfter', 'Fans')} ${info(L('Die Anschlüsse des Mainboard-Chips. Bei „NAS Pulse steuert“ übernimmt NAS Pulse den Lüfter; sonst bleibt er beim BIOS. Mit „Messen“ fährt NAS Pulse den Lüfter einmal von 100 % bis 10 % durch und zeigt, ab wann er dreht.', 'The headers of the mainboard chip. With “NAS Pulse controls” NAS Pulse takes over the fan; otherwise it stays with the BIOS. “Measure” runs the fan once from 100 % down to 10 % and shows at which point it starts spinning.'))}<span class="right" data-slot="fmaster"></span></div>
      <div id="fan-tbl"><div class="empty">${L('lade…', 'loading…')}</div></div><div data-slot="fonly"></div></div>
    <div class="panel mb"><div class="panel-h">${L('Regeln', 'Rules')} ${info(L('Wenn eine Bedingung erfüllt ist, gilt „Dann“, sonst „Sonst“. Lüfterwerte gelten, solange die Regel aktiv ist – bei mehreren Regeln für denselben Lüfter gewinnt der höchste Wert. Nachrichten und Container-Aktionen laufen einmal beim Umschalten.', 'If a condition is met, “Then” applies, otherwise “Else”. Fan values apply as long as the rule is active – with several rules for the same fan, the highest value wins. Messages and container actions run once when the rule switches.'))}
      <span class="right"><select id="rule-tpl" aria-label="${L('Vorlage einfügen', 'Insert template')}"><option value="">${L('Vorlage …', 'Template …')}</option><option value="curve">${L('Platten-Kurve', 'Disk curve')}</option><option value="parity">${L('Paritätsprüfung → mehr Luft', 'Parity check → more airflow')}</option><option value="quiet">${L('Leise, wenn Platten schlafen', 'Quiet when disks are asleep')}</option><option value="hot">${L('Bei Hitze Container pausieren', 'Pause container when hot')}</option><option value="ssd">${L('Warnung: SSD heiss', 'Warning: SSD hot')}</option></select>
      <button class="btn small" data-act="fan:new">${L('Neue Regel', 'New rule')}</button></span></div><div id="rule-edit"></div><div data-slot="rules"></div></div>
    <div class="panel"><div class="panel-h">${L('Drehzahl-Verlauf', 'Fan speed history')} <span class="right">${seg('frange', [[3600, '1 h'], [6 * 3600, '6 h'], [86400, '24 h'], [7 * 86400, L('7 Tage', '7 days')]], S.fanRange)}</span></div>
      <figure class="hchart"><figcaption><b>${L('Umdrehungen pro Minute', 'Revolutions per minute')}</b><span data-slot="flg"></span></figcaption><canvas class="chart" id="ch-fan"></canvas></figure></div></div>`,
  init() {
    FANS.edit = null; FANS.idx = null; this.histOk = false;
    const root = $('#fanpage');
    root.addEventListener('change', (e) => {
      const t = e.target;
      if (t.id === 'fan-en') return this.master(t);
      if (t.id === 'rule-tpl') { if (t.value) this.openEditor({ id: '', on: true, any: false, ...RULE_TPL[t.value]() }, null); t.value = ''; return; }
      if (t.dataset.ron != null) { const rules = structuredClone(FANS.d.rules); rules[+t.dataset.ron].on = t.checked; this.saveRules(rules, t.checked ? L('Regel eingeschaltet', 'Rule turned on') : L('Regel ausgeschaltet', 'Rule turned off')); return; }
      if (t.matches('[data-rt],[data-rcm]')) { this.readEditor(); this.drawEditor(); }
    });
    root.addEventListener('input', (e) => { if (e.target.id === 'fman-p') $('#fman-o').textContent = `${e.target.value} %`; });
    this.load(); this.loadHist();
    S.timer = setInterval(() => this.loadHist(), 60000);
  },
  async load() {
    try { FANS.d = await api('/api/fans'); } catch (e) { toast(e.message, true); return; }
    if (S.page !== 'fans') return;
    this.drawTable(); this.drawRules(S.snap); if (S.snap) this.update(S.snap);
  },
  async master(inp) {
    try {
      FANS.d = await api('/api/fans/config', { method: 'POST', body: { enabled: inp.checked } });
      const n = FANS.d.state.fans.filter((f) => f.managed).length;
      toast(inp.checked ? (n ? L(`NAS Pulse steuert jetzt ${n} Lüfter`, `NAS Pulse now controls ${n} fan${n === 1 ? '' : 's'}`) : L('Eingeschaltet – jetzt bei den Lüftern „NAS Pulse steuert“ wählen und speichern', 'Turned on – now select “NAS Pulse controls” for the fans and save')) : L('Ausgeschaltet – die Lüfter gehören wieder dem BIOS', 'Turned off – the fans are back under BIOS control'));
    } catch (e) { inp.checked = !inp.checked; toast(e.message, true); }
  },
  drawTable() {
    const el = $('#fan-tbl'), st = FANS.d?.state; if (!el || !st) return;
    if (!st.available) { el.innerHTML = `<div class="empty">${L('Keine steuerbaren Lüfter-Anschlüsse gefunden – siehe Hinweis oben.', 'No controllable fan headers found – see the note above.')}</div>`; return; }
    const dis = (f) => (f.writable ? '' : 'disabled');
    const mp = n0(st.manual?.pct ?? 100);
    el.innerHTML = `${st.writable ? `<div class="fman"><div class="fman-c"><b>${L('Leistung von Hand', 'Manual power')}</b>
        <input type="range" id="fman-p" min="30" max="100" step="5" value="${mp}" aria-label="${L('Leistung aller Lüfter in Prozent', 'Power of all fans in percent')}"><output id="fman-o" for="fman-p" class="num">${mp} %</output>
        <select id="fman-t" aria-label="${L('Wie lange', 'How long')}"><option value="">${L('bis ich beende', 'until I stop it')}</option><option value="15">15 min</option><option value="60">1 h</option><option value="240">4 h</option></select>
        <button type="button" class="btn small primary" data-act="fan:man">${L('Übernehmen', 'Apply')}</button><button type="button" class="btn small" data-act="fan:full">${L('Volle Leistung', 'Full power')}</button></div>
        <div data-slot="fmanst"></div></div>` : ''}<div class="tbl-wrap"><table class="utbl fantbl"><thead><tr><th>${L('Anschluss', 'Header')}</th><th>${L('Name', 'Name')}</th><th class="r">${L('Drehzahl', 'Speed')}</th><th>${L('Leistung', 'Power')}</th><th>${L('Wer steuert', 'Controlled by')}</th><th>${L('NAS Pulse steuert', 'NAS Pulse controls')}</th><th class="r" data-tip="${L('Darunter geht NAS Pulse nie', 'NAS Pulse never goes below this')}">${L('Minimum', 'Minimum')}</th><th class="r" data-tip="${L('Gilt, wenn keine Regel etwas verlangt', 'Applies when no rule asks for anything')}">${L('Grundwert', 'Base value')}</th><th></th></tr></thead><tbody>
      ${st.fans.map((f) => `<tr data-fid="${esc(f.id)}"><td><b>${esc(f.label)}</b><div class="muted small">${esc(f.chip)} · ${L('Kanal', 'Channel')} ${f.idx}</div></td>
        <td><input type="text" name="name" value="${esc(f.name)}" placeholder="${L('z. B. Platten vorne', 'e.g. front disks')}" maxlength="40" class="in-w"></td>
        <td class="r num" data-c="rpm"></td><td data-c="pct"></td><td class="small" data-c="mode"></td>
        <td><span class="switch"><input type="checkbox" role="switch" name="managed" ${f.managed ? 'checked' : ''} ${dis(f)} aria-label="${esc(f.label)}: ${L('NAS Pulse steuert', 'NAS Pulse controls')}"><i></i></span></td>
        <td class="r nowrap"><input type="number" name="min_pct" min="0" max="100" value="${n0(f.min_pct)}" class="in-n" ${dis(f)}> %</td>
        <td class="r nowrap"><input type="number" name="base_pct" min="0" max="100" value="${n0(f.base_pct)}" class="in-n" ${dis(f)}> %</td>
        <td class="r"><button type="button" class="btn xs" data-act="fan:cal" data-fid="${esc(f.id)}" ${dis(f)}>${L('Messen', 'Measure')}</button><div class="muted small" data-c="cal"></div></td></tr>`).join('')}
      </tbody></table></div>
      <div class="sf-actions"><button type="button" class="btn small primary" data-act="fan:save" ${st.writable ? '' : 'disabled'}>${L('Lüfter speichern', 'Save fans')}</button>
        <span class="muted small">${L('Minimum 0 % heisst: der Lüfter darf stehen. Ein Lüfter ohne Regel läuft mit dem Grundwert.', 'Minimum 0 % means the fan may stop. A fan without a rule runs at the base value.')}</span></div>`;
  },
  live(s) {
    const st = s.fanctl; if (!st) return;
    const by = Object.fromEntries(st.fans.map((f) => [f.id, f]));
    document.querySelectorAll('#fan-tbl tr[data-fid]').forEach((tr) => {
      const f = by[tr.dataset.fid]; if (!f) return;
      const put = (c, h) => { const el = tr.querySelector(`[data-c="${c}"]`); if (el && el._h !== h) { el._h = h; el.innerHTML = h; } };
      put('rpm', !f.has_rpm ? `<span class="muted" data-tip="${L('Für diesen Kanal gibt es keinen Drehzahlsensor', 'This channel has no speed sensor')}">–</span>` : f.rpm ? `${n0(f.rpm)} ${L('U/min', 'rpm')}` : `<span class="t-warn">${L('steht', 'stopped')}</span>`);
      put('pct', f.pct != null ? `<div class="cell-bar">${bar(f.pct, 'accent')}<span class="small num">${n0(f.pct)} %</span></div>` : '–');
      put('mode', (f.calibrating ? tag(L('wird gemessen …', 'measuring …'), 'info') : f.mode_key === 'np' ? `${tag('NAS Pulse', 'acc')}${f.target != null ? `<div class="muted">${L('Ziel', 'Target')} ${n0(f.target)} % · ${esc(f.why || '')}</div>` : ''}` : tag(f.mode_key === 'auto' ? L('BIOS (automatisch)', 'BIOS (automatic)') : f.mode)
          + (f.writable && (f.mode_key === 'full' || f.mode_key === 'manual') ? ` <button type="button" class="btn xs" data-act="fan:bios" data-fid="${esc(f.id)}" data-tip="${L('Zurück auf die automatische Lüfterkurve aus dem BIOS', 'Back to the automatic fan curve from the BIOS')}">${L('Ans BIOS', 'Back to BIOS')}</button>` : ''))
        + (f.error ? `<div class="t-crit">${esc(f.error)}</div>` : '') + (f.writable ? '' : `<div class="muted">${L('nur lesbar', 'read-only')}</div>`));
      put('cal', f.calib ? (f.calib.spin ? L(`dreht ab ${n0(f.calib.spin)} % · max ${n0(f.calib.max_rpm)} U/min`, `spins from ${n0(f.calib.spin)} % · max ${n0(f.calib.max_rpm)} rpm`) : L('keine Drehzahl gemessen', 'no speed measured')) : '');
    });
    const known = new Set(st.fans.map((f) => f.label));
    const only = (s.sensors.fans || []).filter((f) => !known.has(f.label));
    setSlot('fonly', only.length ? `<div class="muted small" style="margin-top:10px">${L('Nur messbar (kein steuerbarer Anschluss):', 'Readings only (no controllable header):')} ${only.map((f) => `${esc(f.label)} <b>${f.rpm ? n0(f.rpm) + ' ' + L('U/min', 'rpm') : L('steht', 'stopped')}</b>`).join(' · ')}</div>` : '');
  },
  status(s) {
    const st = s.fanctl; if (!st) return;
    const p = [];
    if (st.emergency) p.push(L(`<div class="banner bad">${ico('warn')} <b>Notbremse:</b> ${esc(st.emergency)} – alle gesteuerten Lüfter laufen mit 100 %, bis es wieder kühler ist.</div>`,
      `<div class="banner bad">${ico('warn')} <b>Emergency brake:</b> ${esc(st.emergency)} – all controlled fans run at 100 % until it cools down again.</div>`));
    if (st.reason === 'nochip') { const dv = st.driver || {}; p.push(L(`<div class="banner"><b>Keine steuerbaren Lüfter gefunden.</b> Es fehlt der Treiber für den Sensor-Chip auf dem Mainboard${dv.board ? ` (${esc(dv.vendor)} ${esc(dv.board)})` : ''}. ${dv.unraid === false ? 'Im Terminal des Servers reicht:' : 'Ein Plugin braucht es dafür nicht – im Unraid-Terminal (oben rechts <b>&gt;_</b>) reicht:'}
      <div class="copyrow"><code id="drv-cmd">${esc(dv.cmd || 'modprobe nct6775')}</code><button class="btn small" data-act="fan:copy" data-t="drv-cmd">Kopieren</button></div>
      Danach diese Seite neu laden – NAS Pulse findet die Lüfter von selbst. Klappt es, den Treiber dauerhaft laden (übersteht Neustarts):
      <div class="copyrow"><code id="drv-go">${esc(dv.persist || '')}</code><button class="btn small" data-act="fan:copy" data-t="drv-go">Kopieren</button></div>
      <span class="muted small">${dv.driver === 'it87' ? 'Bei Gigabyte meist <code>it87</code>; findet es nichts, <code>modprobe nct6775</code> probieren.' : 'Findet es nichts, <code>modprobe it87</code> probieren (manche Gigabyte-/ältere Boards).'}${dv.unraid === false ? '' : ' Bequemer mit Oberfläche: Plugin <b>Dynamix System Temperature</b> → „Detect“ → „Load drivers“.'} Im BIOS die Lüfteranschlüsse auf <b>PWM</b> stellen.${dv.loaded?.length ? ` Geladen ist schon: <code>${dv.loaded.map(esc).join(', ')}</code> – dann liefert der Chip keine Lüfter-Ausgänge.` : ''}</span></div>`,
      `<div class="banner"><b>No controllable fans found.</b> The driver for the sensor chip on the mainboard is missing${dv.board ? ` (${esc(dv.vendor)} ${esc(dv.board)})` : ''}. ${dv.unraid === false ? 'In the server’s terminal, this is all it takes:' : 'No plugin needed – in the Unraid terminal (top right <b>&gt;_</b>), this is all it takes:'}
      <div class="copyrow"><code id="drv-cmd">${esc(dv.cmd || 'modprobe nct6775')}</code><button class="btn small" data-act="fan:copy" data-t="drv-cmd">Copy</button></div>
      Then reload this page – NAS Pulse finds the fans on its own. If it works, load the driver permanently (survives reboots):
      <div class="copyrow"><code id="drv-go">${esc(dv.persist || '')}</code><button class="btn small" data-act="fan:copy" data-t="drv-go">Copy</button></div>
      <span class="muted small">${dv.driver === 'it87' ? 'On Gigabyte usually <code>it87</code>; if it finds nothing, try <code>modprobe nct6775</code>.' : 'If it finds nothing, try <code>modprobe it87</code> (some Gigabyte/older boards).'}${dv.unraid === false ? '' : ' More convenient with a UI: plugin <b>Dynamix System Temperature</b> → “Detect” → “Load drivers”.'} In the BIOS, set the fan headers to <b>PWM</b>.${dv.loaded?.length ? ` Already loaded: <code>${dv.loaded.map(esc).join(', ')}</code> – in that case the chip provides no fan outputs.` : ''}</span></div>`)); }
    if (st.reason === 'readonly') p.push(L(`<div class="banner"><b>Lüfter gefunden, aber NAS Pulse darf sie nicht verstellen.</b> ${st.driver?.unraid === false ? 'In der docker-compose.yml beim Pfad <code>/sys:/host/sys</code> das <code>:ro</code> weglassen und <code>docker compose up -d</code>.' : 'In Unraid: Docker → NAS Pulse → Edit → „Show more settings“ → beim Pfad <b>sys</b> auf Edit → Access Mode <b>Read/Write</b> → Apply.'} Ablesen klappt auch ohne.</div>`,
      `<div class="banner"><b>Fans found, but NAS Pulse isn’t allowed to change them.</b> ${st.driver?.unraid === false ? 'In docker-compose.yml, remove the <code>:ro</code> from the path <code>/sys:/host/sys</code> and run <code>docker compose up -d</code>.' : 'In Unraid: Docker → NAS Pulse → Edit → “Show more settings” → Edit on the path <b>sys</b> → Access Mode <b>Read/Write</b> → Apply.'} Reading works without it.</div>`));
    if (st.autofan) p.push(L(`<div class="banner bad">${ico('warn')} <b>Dynamix Auto Fan Control ist eingeschaltet.</b> Zwei Programme sollten nicht dieselben Lüfter steuern – entweder dort ausschalten oder hier nur Lüfter übernehmen, die das Plugin nicht steuert.</div>`,
      `<div class="banner bad">${ico('warn')} <b>Dynamix Auto Fan Control is turned on.</b> Two programs shouldn’t control the same fans – either turn it off there or only take over fans here that the plugin doesn’t control.</div>`));
    const mn = st.manual;
    setSlot('fmanst', mn ? `<div class="fman-on">${tag(L('von Hand', 'manual'), 'acc')} <span>${L(`Alle Lüfter fest auf <b>${n0(mn.pct)} %</b>`, `All fans fixed at <b>${n0(mn.pct)} %</b>`)} · ${mn.left != null ? L(`noch ${fmtDur(mn.left)}`, `${fmtDur(mn.left)} left`) : L('bis du beendest, auch nach einem Neustart', 'until you stop it, even after a restart')}. ${L('Regeln für Lüfter ruhen so lange.', 'Fan rules are paused meanwhile.')}</span> <button type="button" class="btn small" data-act="fan:manoff">${L('Beenden', 'Stop')}</button></div>`
      : `<div class="muted small">${L('Stellt alle Lüfter fest auf diesen Wert, auch nicht ausgewählte. Unter das Minimum in der Tabelle geht es nie. Hängt eine Pumpe an einem Anschluss, dort das Minimum auf 100 % setzen.', 'Sets all fans to this fixed value, including ones not selected. It never goes below the minimum in the table. If a pump is connected to a header, set its minimum to 100 %.')}</div>`);
    if ((st.enabled || mn) && !st.emergency) p.push(L(`<div class="muted small fan-safe">Sicherheitsnetz: Ab ${n0(st.limits.disk)} °C an einer Platte, ${n0(st.limits.nvme)} °C an einer SSD oder ${n0(st.limits.cpu)} °C an der CPU laufen alle gesteuerten Lüfter mit 100 % (Grenzen unter Einstellungen → Alarme). Beim Ausschalten oder Beenden bekommt das BIOS die Lüfter zurück.</div>`,
      `<div class="muted small fan-safe">Safety net: at ${n0(st.limits.disk)} °C on a disk, ${n0(st.limits.nvme)} °C on an SSD or ${n0(st.limits.cpu)} °C on the CPU, all controlled fans run at 100 % (limits under Settings → Alert thresholds). When turned off or shut down, the BIOS gets the fans back.</div>`));
    setSlot('fstat', p.join(''));
    setSlot('fmaster', `<label class="fm"><span class="small">${st.enabled ? L('NAS Pulse steuert', 'NAS Pulse controls') : L('Steuerung aus', 'Control off')}</span><span class="switch"><input type="checkbox" role="switch" id="fan-en" ${st.enabled ? 'checked' : ''} ${st.writable ? '' : 'disabled'} aria-label="${L('Lüftersteuerung durch NAS Pulse', 'Fan control by NAS Pulse')}"><i></i></span></label>`);
  },
  drawRules(s) {
    if (!FANS.d) return;
    const rules = FANS.d.rules || [], rs = Object.fromEntries((s?.rules || FANS.d.rule_state || []).map((x) => [x.id, x]));
    setSlot('rules', (rules.length ? `<div class="rules">${rules.map((r, i) => {
      const st = rs[r.id] || {}, on = r.on !== false, a = st.active;
      const status = !on ? L('aus', 'off') : a == null ? L('wartet auf Messwerte', 'waiting for readings') : a ? L(`Dann aktiv · seit ${fmtDur(now() - st.since)}`, `Then active · for ${fmtDur(now() - st.since)}`) : r.else.type !== 'none' ? L(`Sonst aktiv · seit ${fmtDur(now() - st.since)}`, `Else active · for ${fmtDur(now() - st.since)}`) : L('Bedingung nicht erfüllt', 'Condition not met');
      return `<div class="rule ${on ? '' : 'off'} ${on && a ? 'act' : ''}"><div class="rule-h"><span class="dot ${on && a ? 'ok' : 'idle'}"></span><b>${esc(r.name)}</b><span class="muted small">${status}${st.pending ? L(' · schaltet gleich um', ' · switching shortly') : ''}</span>
        <span class="right"><span class="switch"><input type="checkbox" role="switch" data-ron="${i}" ${on ? 'checked' : ''} aria-label="${L(`Regel ${esc(r.name)} ein oder aus`, `Turn rule ${esc(r.name)} on or off`)}"><i></i></span>
        <button class="btn xs" data-act="fan:edit" data-i="${i}">${L('Bearbeiten', 'Edit')}</button><button class="btn xs icon ghost" data-act="fan:del" data-i="${i}" aria-label="${L('Regel löschen', 'Delete rule')}" data-tip="${L('Regel löschen', 'Delete rule')}">${ico('xc')}</button></span></div>
        <div class="rule-s"><span class="kw">${L('Wenn', 'If')}</span> ${r.conds.length ? r.conds.map((c) => esc(FANS.cond(c))).join(` <span class="kw">${r.any ? L('oder', 'or') : L('und', 'and')}</span> `) : L('immer', 'always')}
        <span class="kw">${L('dann', 'then')}</span> ${FANS.act(r.then)}${r.else.type !== 'none' ? ` <span class="kw">${L('sonst', 'else')}</span> ${FANS.act(r.else)}` : ''}${r.hold ? ` <span class="muted small">· ${L('umschalten frühestens nach', 'switch no sooner than after')} ${fmtDur(r.hold)}</span>` : ''}</div>
        ${st.error ? `<div class="t-crit small">${esc(st.error)}</div>` : ''}</div>`; }).join('')}</div>`
      : `<div class="empty">${L('Noch keine Regeln. Mit „Neue Regel“ oder einer Vorlage anfangen.', 'No rules yet. Start with “New rule” or a template.')}</div>`)
      + `<div class="muted small" style="margin-top:10px">${L('Mehrere Regeln für denselben Lüfter: der höchste Wert gewinnt. Temperaturen haben 2 °C Spielraum, damit nichts hin- und herspringt. Container-Aktionen und Nachrichten laufen nur beim Umschalten, nicht direkt nach dem Start.', 'Several rules for the same fan: the highest value wins. Temperatures have 2 °C of headroom so nothing flips back and forth. Container actions and messages only run when a rule switches, not right after startup.')}</div>`);
  },
  openEditor(rule, idx) {
    FANS.edit = structuredClone(rule); FANS.idx = idx;
    this.drawEditor();
    $('#rule-edit')?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  },
  drawEditor() {
    const el = $('#rule-edit'), r = FANS.edit; if (!el) return;
    if (!r) { el.innerHTML = ''; return; }
    const mets = FANS.d.metrics;
    const mopt = (cur) => mets.map((m) => `<option value="${esc(m.key)}" ${m.key === cur ? 'selected' : ''}>${esc(m.label)}${m.value != null ? ` (${L('jetzt', 'now')} ${esc(FANS.val(m, m.value))})` : ''}</option>`).join('');
    const cond = (c, j) => { const m = FANS.met(c.m); return `<div class="rc"><select data-f="m" data-rcm aria-label="${L('Messwert', 'Metric')}">${mopt(c.m)}</select>
      ${m.kind === 'bool' ? `<select data-f="op" aria-label="${L('Vergleich', 'Comparison')}"><option value="==" ${c.op !== '!=' ? 'selected' : ''}>${L('ist', 'is')}</option><option value="!=" ${c.op === '!=' ? 'selected' : ''}>${L('ist nicht', 'is not')}</option></select><input type="hidden" data-f="v" value="1"><span class="small">${L('erfüllt', 'met')}</span>`
        : `<select data-f="op" aria-label="${L('Vergleich', 'Comparison')}">${Object.entries(OPS_T).map(([o, l]) => `<option value="${o}" ${o === c.op ? 'selected' : ''}>${esc(o)}  ${l}</option>`).join('')}</select><input type="number" step="any" data-f="v" value="${c.v ?? ''}" class="in-n" aria-label="${L('Wert', 'Value')}"><span class="muted small">${esc(m.unit)}</span>`}
      <button type="button" class="btn xs icon ghost" data-act="fan:cdel" data-j="${j}" aria-label="${L('Bedingung entfernen', 'Remove condition')}">${ico('xc')}</button></div>`; };
    const fsel = (a) => `<div class="fsel">${[{ id: '*', label: L('alle gesteuerten', 'all controlled') }, ...FANS.d.state.fans.filter((f) => f.writable)].map((f) => `<label class="chk"><input type="checkbox" data-f="fans" value="${esc(f.id)}" ${(a.fans || []).includes(f.id) ? 'checked' : ''}> ${esc(f.id === '*' ? L('alle gesteuerten', 'all controlled') : (f.name || f.label))}${f.id !== '*' && !f.managed ? ` <span class="muted small">${L('(nicht übernommen)', '(not taken over)')}</span>` : ''}</label>`).join('')}</div>`;
    const act = (a, br) => {
      const t = a.type || 'none';
      let x = `<select data-f="type" data-rt="${br}" aria-label="${L('Aktion', 'Action')}">${ACT_T.map(([v, l]) => `<option value="${v}" ${v === t ? 'selected' : ''}>${l}</option>`).join('')}</select>`;
      if (t === 'fan') x += `${fsel(a)}<label class="inl">${L('auf', 'to')} <input type="number" data-f="pct" min="0" max="100" value="${a.pct ?? 60}" class="in-n"> %</label>`;
      if (t === 'curve') x += `${fsel(a)}<div class="inl">${L('nach', 'by')} <select data-f="m" aria-label="${L('Messwert der Kurve', 'Curve metric')}">${mopt(a.m || 'hdd_max')}</select></div>
        <div class="inl">${L('bei', 'at')} <input type="number" step="any" data-f="lo" value="${a.lo ?? 35}" class="in-n"> → <input type="number" data-f="plo" min="0" max="100" value="${a.plo ?? 30}" class="in-n"> %, ${L('bei', 'at')} <input type="number" step="any" data-f="hi" value="${a.hi ?? 45}" class="in-n"> → <input type="number" data-f="phi" min="0" max="100" value="${a.phi ?? 100}" class="in-n"> %, ${L('dazwischen gleitend', 'smooth in between')}</div>`;
      if (t === 'notify') x += `<input type="text" data-f="text" maxlength="200" value="${esc(a.text || '')}" placeholder="${L('Text der Nachricht', 'Message text')}" class="in-w">`;
      if (t === 'container') x += `<select data-f="name" aria-label="Container">${FANS.d.containers.map((n) => `<option ${n === a.name ? 'selected' : ''}>${esc(n)}</option>`).join('')}</select><select data-f="action" aria-label="${L('Container-Aktion', 'Container action')}">${Object.entries(CT_T).map(([v, l]) => `<option value="${v}" ${v === a.action ? 'selected' : ''}>${l}</option>`).join('')}</select>${FANS.d.allow_actions ? '' : `<span class="t-warn small">${L('Eingriffe sind ausgeschaltet (Einstellungen → Eingriffe) – wird nicht ausgeführt.', 'Actions are turned off (Settings → Actions) – this won’t run.')}</span>`}`;
      return `<div class="ract" data-br="${br}">${x}</div>`;
    };
    el.innerHTML = `<div class="redit"><div class="rrow"><label class="inl"><b>${L('Name', 'Name')}</b> <input type="text" id="re-name" maxlength="60" value="${esc(r.name || '')}" class="in-w"></label></div>
      <div class="rrow"><span class="kw">${L('Wenn', 'If')}</span><select id="re-any" aria-label="${L('Verknüpfung', 'Combination')}"><option value="0" ${!r.any ? 'selected' : ''}>${L('alle Bedingungen erfüllt sind', 'all conditions are met')}</option><option value="1" ${r.any ? 'selected' : ''}>${L('eine davon erfüllt ist', 'any of them is met')}</option></select></div>
      <div class="rconds">${r.conds.map(cond).join('') || `<div class="muted small">${L('Keine Bedingung = gilt immer (passt für eine Temperatur-Kurve).', 'No condition = always applies (fits a temperature curve).')}</div>`}<button type="button" class="btn xs" data-act="fan:cadd">${L('+ Bedingung', '+ Condition')}</button></div>
      <div class="rrow"><span class="kw">${L('Dann', 'Then')}</span>${act(r.then, 'then')}</div>
      <div class="rrow"><span class="kw">${L('Sonst', 'Else')}</span>${act(r.else, 'else')}</div>
      <div class="rrow"><label class="inl">${L('Umschalten frühestens nach', 'Switch no sooner than after')} <input type="number" id="re-hold" min="0" max="86400" value="${r.hold || 0}" class="in-n"> ${L('Sekunden', 'seconds')}</label></div>
      <div class="sf-actions"><button type="button" class="btn small primary" data-act="fan:rsave">${L('Regel speichern', 'Save rule')}</button><button type="button" class="btn small ghost" data-act="fan:rcancel">${L('Abbrechen', 'Cancel')}</button></div></div>`;
  },
  readEditor() {
    const el = $('#rule-edit .redit'), r = FANS.edit; if (!el || !r) return r;
    r.name = $('#re-name').value.trim(); r.any = $('#re-any').value === '1'; r.hold = +$('#re-hold').value || 0;
    r.conds = [...el.querySelectorAll('.rc')].map((row) => {
      const g = (f) => row.querySelector(`[data-f="${f}"]`)?.value, m = g('m'), kind = FANS.met(m).kind;
      if (kind === 'bool') return { m, op: g('op') === '!=' ? '!=' : '==', v: 1 };
      return { m, op: g('op') || '>', v: g('v') === '' || g('v') == null ? null : +g('v') };
    });
    for (const br of ['then', 'else']) {
      const box = el.querySelector(`.ract[data-br="${br}"]`), a = { type: box.querySelector('[data-f="type"]').value };
      box.querySelectorAll('[data-f]').forEach((inp) => { const f = inp.dataset.f; if (f === 'type') return; if (f === 'fans') { a.fans ||= []; if (inp.checked) a.fans.push(inp.value); return; } a[f] = inp.type === 'number' ? (inp.value === '' ? null : +inp.value) : inp.value; });
      const old = r[br] || {};
      if (a.type !== old.type) { if (['fan', 'curve'].includes(a.type) && !a.fans?.length) a.fans = old.fans?.length ? old.fans : ['*']; if (a.type === 'container' && !a.action) a.action = br === 'then' ? 'pause' : 'unpause'; }
      r[br] = a;
    }
    return r;
  },
  async saveRules(list, msg = L('Regeln gespeichert', 'Rules saved')) {
    try { FANS.d = await api('/api/fans/rules', { method: 'POST', body: { rules: list } }); toast(msg); this.drawRules(S.snap); return true; }
    catch (e) { toast(e.message, true); this.drawRules(S.snap); return false; }
  },
  async act(a, d) {
    const rules = structuredClone(FANS.d?.rules || []);
    if (a === 'copy') { const t = $('#' + d.t)?.textContent || ''; try { await navigator.clipboard.writeText(t); toast(L('Kopiert', 'Copied')); } catch { toast(L('Kopieren nicht möglich – bitte markieren und kopieren', 'Copying not possible – please select and copy manually'), true); } return; }
    if (a === 'new') return this.openEditor({ id: '', name: L('Neue Regel', 'New rule'), on: true, any: false, conds: [{ m: 'hdd_max', op: '>', v: 40 }], then: { type: 'fan', fans: ['*'], pct: 80 }, else: { type: 'none' }, hold: 0 }, null);
    if (a === 'edit') return this.openEditor(rules[+d.i], +d.i);
    if (a === 'del') { if (!confirm(L(`Regel „${rules[+d.i].name}“ löschen?`, `Delete rule “${rules[+d.i].name}”?`))) return; rules.splice(+d.i, 1); return this.saveRules(rules, L('Regel gelöscht', 'Rule deleted')); }
    if (a === 'cadd') { this.readEditor(); FANS.edit.conds.push({ m: 'hdd_max', op: '>', v: 40 }); return this.drawEditor(); }
    if (a === 'cdel') { this.readEditor(); FANS.edit.conds.splice(+d.j, 1); return this.drawEditor(); }
    if (a === 'rcancel') { FANS.edit = null; return this.drawEditor(); }
    if (a === 'rsave') {
      const r = this.readEditor();
      if (FANS.idx != null) rules[FANS.idx] = r; else rules.push(r);
      if (await this.saveRules(rules)) { FANS.edit = null; this.drawEditor(); }
      return;
    }
    if (a === 'save') {
      const fans = {};
      document.querySelectorAll('#fan-tbl tr[data-fid]').forEach((tr) => { const g = (n) => tr.querySelector(`[name="${n}"]`);
        fans[tr.dataset.fid] = { name: g('name').value.trim(), managed: g('managed').checked, min_pct: +g('min_pct').value, base_pct: +g('base_pct').value }; });
      try { FANS.d = await api('/api/fans/config', { method: 'POST', body: { fans } }); toast(FANS.d.state.enabled ? L('Gespeichert', 'Saved') : L('Gespeichert – die Steuerung oben rechts ist noch aus', 'Saved – the control switch at the top right is still off')); this.drawRules(S.snap); }
      catch (e) { toast(e.message, true); }
      return;
    }
    if (a === 'man' || a === 'full' || a === 'manoff') {
      const inp = $('#fman-p'), out = $('#fman-o');
      if (a === 'full') { inp.value = 100; out.textContent = '100 %'; }
      try {
        FANS.d = await api('/api/fans/manual', { method: 'POST', body: a === 'manoff' ? { off: true } : { pct: +inp.value, minutes: +$('#fman-t').value || null } });
        toast(a === 'manoff' ? L('Beendet – die Lüfter laufen wieder wie vorher', 'Stopped – the fans run as before again') : L(`Alle Lüfter auf ${inp.value} %`, `All fans at ${inp.value} %`));
        if (S.snap) { S.snap.fanctl = FANS.d.state; this.update(S.snap); }
      } catch (e) { toast(e.message, true); }
      return;
    }
    if (a === 'bios') {
      try { FANS.d = { ...FANS.d, state: (await api('/api/fans/bios', { method: 'POST', body: { id: d.fid } })).state }; toast(L('Lüfter läuft wieder nach der BIOS-Kurve', 'Fan is back on the BIOS curve')); }
      catch (e) { toast(e.message, true); }
      return;
    }
    if (a === 'cal') {
      if (!confirm(L('Der Lüfter wird jetzt ca. 50 Sekunden lang von 100 % bis 10 % durchgefahren und die Drehzahl gemessen. Wird es dabei zu heiss, bricht NAS Pulse ab. Starten?', 'The fan will now be run from 100 % down to 10 % for about 50 seconds while its speed is measured. If it gets too hot, NAS Pulse aborts. Start?'))) return;
      try { const r = await api('/api/fans/calibrate', { method: 'POST', body: { id: d.fid } }); toast(L(`Messe … (ca. ${r.seconds} s) – das Ergebnis steht danach in der Tabelle und im Protokoll`, `Measuring … (about ${r.seconds} s) – the result will then appear in the table and the log`)); setTimeout(() => S.page === 'fans' && this.load(), (r.seconds + 3) * 1000); }
      catch (e) { toast(e.message, true); }
    }
  },
  async loadHist() {
    const fans = (S.snap?.sensors?.fans || []).map((f) => f.label);
    if (!fans.length) { setSlot('flg', ''); return; }
    this.histOk = true;
    try {
      const h = await api(`/api/history?keys=${fans.map((l) => encodeURIComponent('fan:' + l)).join(',')}&range=${S.fanRange}`);
      if (S.page !== 'fans') return;
      const ser = fans.map((l, i) => ({ label: l, color: PAL[i % PAL.length], data: (h.series['fan:' + l] || []).map((p) => [p[0], p[1]]) })).filter((x) => x.data.some((p) => p[1] > 0));
      const name = (l) => { const f = (FANS.d?.state.fans || []).find((x) => x.label === l); return f?.name ? `${f.name} (${l})` : l; };
      chart('ch-fan', { gap: Math.max(900, (h.bucket || 0) * 3), fmt: (v) => n0(v) })?.set(ser.map((x) => ({ ...x, label: name(x.label) })));
      setSlot('flg', legend(ser.map((x) => [name(x.label), x.color])));
    } catch (e) { console.warn(e); }
  },
  update(s) { this.status(s); this.live(s); this.drawRules(s); if (!this.histOk) this.loadHist(); },
};

/* ------------------------------------------------------------------ Aktionen */
async function doAction(d) {
  const [kind, act] = d.act.split(':');
  if (kind === 'ui') {
    if (act === 'theme') setTheme(dark() ? 'light' : 'dark');
    else if (act === 'palette') palettePop(!$('#palpop'));
    else if (act === 'pal') { setTheme(null, d.pal); palettePop(false); }
    else if (act === 'unifi-setup') { S.scrollUnifi = true; if (location.hash === '#settings') SETTINGS.renderAll(); else location.hash = 'settings'; }
    else if (act === 'logout') { await api('/api/logout', { method: 'POST' }).catch(() => {}); showLogin(); }
    return;
  }
  if (kind === 'fan') return PAGES.fans.act(act, d);
  if (kind === 'srv') return SRVSET.act(act, d);
  if (kind === 'bk') {
    if (act === 'help') return BACKUP.help();
    if (act === 'copy') { const t = $('#' + (d.t || 'bk-url'))?.textContent || ''; try { await navigator.clipboard.writeText(t); toast(L('Adresse kopiert', 'Address copied')); } catch { toast(L('Kopieren nicht möglich – bitte markieren und kopieren', 'Copying not possible – please select and copy manually'), true); } return; }
    if (act === 'del') { if (!confirm(L(`Überwachung für „${d.job}“ entfernen? Meldet sich das Backup wieder, erscheint es neu.`, `Remove monitoring for “${d.job}”? If the backup reports in again, it will reappear.`))) return; await api(`/api/backups/${encodeURIComponent(d.job)}`, { method: 'DELETE' }); toast(L('Entfernt', 'Removed')); return; }
  }
  if (kind === 'upd' && act === 'check') {
    toast(L('Prüfe Container-Updates… (dauert ein paar Sekunden)', 'Checking container updates… (takes a few seconds)'));
    try { const r = await api('/api/updates/check', { method: 'POST' }); const n = Object.values(r.items || {}).filter((x) => x.status === 'update').length; toast(n ? L(`${n} Update${n > 1 ? 's' : ''} verfügbar`, `${n} update${n > 1 ? 's' : ''} available`) : L('Alle Container sind aktuell', 'All containers are up to date')); }
    catch (e) { toast(e.message, true); }
    return;
  }
  if (kind === 'rp') {
    if (act === 'preview') { try { const r = await api('/api/report/preview'); setSlot('rp-prev', `<pre class="rprev">${esc(r.text)}</pre>`); } catch (e) { toast(e.message, true); } return; }
    if (act === 'send') { try { await api('/api/report/send', { method: 'POST' }); toast(L('Wochenbericht gesendet', 'Weekly report sent')); } catch (e) { toast(e.message, true); } return; }
    if (act === 'mpreview') { try { const r = await api('/api/report/preview?kind=morning'); setSlot('rp-prev', `<pre class="rprev">${esc(r.title + '\n\n' + r.text)}</pre>`); } catch (e) { toast(e.message, true); } return; }
    if (act === 'msend') { try { await api('/api/report/send?kind=morning', { method: 'POST' }); toast(L('Morgen-Bericht gesendet', 'Morning report sent')); } catch (e) { toast(e.message, true); } return; }
  }
  if (kind === 'st') {
    const r = PAGES.stats.d;
    if (act === 'open') { S.statP = d.p; S.statD = null; location.hash = 'stats'; return; }
    if (act === 'prev' && r) S.statD = r.prev?.date;
    else if (act === 'next' && r) S.statD = r.next_date;
    else if (act === 'today') S.statD = null;
    return PAGES.stats.load();
  }
  try {
    if (kind === 'c') {
      if (act === 'logs') return showLogs(d.id, d.name);
      const body = { action: act };
      if (act === 'limit') {
        const thr = S.snap?.cpu?.threads || 4;
        const v = await promptModal(L(`CPU von „${d.name}“ begrenzen`, `Limit CPU of “${d.name}”`), L(`Wie viele CPU-Kerne darf der Container höchstens nutzen? (z. B. 2 oder 0.5, dein System hat ${thr} Threads). Gilt sofort und bis der Container neu erstellt/aktualisiert wird.`, `How many CPU cores may the container use at most? (e.g. 2 or 0.5, your system has ${thr} threads). Applies immediately and until the container is recreated/updated.`), String(Math.max(1, Math.round(thr / 4))));
        if (v == null) return;
        body.cpus = parseFloat(String(v).replace(',', '.'));
        if (!(body.cpus > 0)) return toast(L('Ungültige Zahl', 'Invalid number'), true);
      } else if (act === 'memlimit') {
        const GB = 1024 ** 3, used = +d.mem || 0, total = S.snap?.mem?.total || 0;
        const sug = Math.max(0.5, Math.ceil((used * 1.5) / GB * 2) / 2);
        const v = await promptModal(L(`RAM von „${d.name}“ begrenzen`, `Limit RAM of “${d.name}”`), L(`Wie viel Arbeitsspeicher darf der Container höchstens nutzen, in GB? (z. B. 2 oder 0.5)${used ? ` Er braucht gerade ${fmtB(used)}.` : ''}${total ? ` Dein Server hat ${fmtB(total)}.` : ''} Gilt sofort und bis der Container neu erstellt/aktualisiert wird.`, `How much memory may the container use at most, in GB? (e.g. 2 or 0.5)${used ? ` It currently uses ${fmtB(used)}.` : ''}${total ? ` Your server has ${fmtB(total)}.` : ''} Applies immediately and until the container is recreated/updated.`), String(sug));
        if (v == null) return;
        const gb = parseFloat(String(v).replace(',', '.'));
        if (!(gb > 0)) return toast(L('Ungültige Zahl', 'Invalid number'), true);
        body.mem = Math.round(gb * GB);
        if (body.mem < used && !(await confirmModal(L('Weniger als gerade belegt', 'Less than currently in use'), L(`„${d.name}“ nutzt gerade ${fmtB(used)}. Bei ${fmtB(body.mem)} muss er sofort Speicher freigeben – schafft er das nicht, beendet ihn das System (Out of Memory).`, `“${d.name}” is currently using ${fmtB(used)}. At ${fmtB(body.mem)} it has to free memory immediately – if it can’t, the system will kill it (out of memory).`), L('Trotzdem begrenzen', 'Limit anyway'), true))) return;
      } else if (['stop', 'restart', 'pause'].includes(act)) {
        const txt = L({ stop: 'stoppen? Der Dienst ist danach nicht erreichbar.', restart: 'neu starten?', pause: 'pausieren? Alle Prozesse werden eingefroren, bis du fortsetzt.' }, { stop: 'The service will be unreachable afterwards.', restart: '', pause: 'All processes will be frozen until you resume.' })[act];
        const ttl = L({ stop: 'Container stoppen', restart: 'Container neu starten', pause: 'Container pausieren' }, { stop: 'Stop container', restart: 'Restart container', pause: 'Pause container' })[act];
        const q = L(`„${d.name}“ ${txt}`, `${{ stop: 'Stop', restart: 'Restart', pause: 'Pause' }[act]} “${d.name}”?${txt ? ' ' + txt : ''}`);
        if (!(await confirmModal(ttl, q, L('Ja', 'Yes'), act === 'stop'))) return;
      }
      const r = await api(`/api/container/${encodeURIComponent(d.id)}/action`, { method: 'POST', body });
      toast(r.message);
    } else if (kind === 'p') {
      const txt = L({
        throttle: `„${d.name}“ drosseln? Der Prozess (und seine Kindprozesse) läuft weiter, bekommt CPU und Festplatte aber nur noch, wenn sonst nichts zu tun ist.`,
        term: `„${d.name}“ (PID ${d.pid}) beenden? Das Programm wird gebeten, sich sauber zu schließen.`,
        kill: `„${d.name}“ (PID ${d.pid}) HART beenden? Ungespeicherte Daten können verloren gehen.`,
      }, {
        throttle: `Throttle “${d.name}”? The process (and its child processes) keeps running, but only gets CPU and disk time when nothing else needs it.`,
        term: `End “${d.name}” (PID ${d.pid})? The program will be asked to close cleanly.`,
        kill: `FORCE-end “${d.name}” (PID ${d.pid})? Unsaved data may be lost.`,
      })[act];
      if (txt && !(await confirmModal(L({ throttle: 'Prozess drosseln', term: 'Prozess beenden', kill: 'Prozess hart beenden' }, { throttle: 'Throttle process', term: 'End process', kill: 'Force-end process' })[act], txt, L('Ja', 'Yes'), act !== 'throttle'))) return;
      const r = await api(`/api/process/${d.pid}/action`, { method: 'POST', body: { action: act, ctime: d.ctime ? +d.ctime : null } });
      toast(r.message);
    } else if (kind === 'sec') {
      toast(L('Prüfung läuft…', 'Scan running…'));
      await api('/api/security/rescan', { method: 'POST' });
      toast(L('Sicherheitsprüfung abgeschlossen', 'Security scan complete'));
    } else if (kind === 'net') {
      toast(L('Speedtest läuft (ca. 20 s)…', 'Speed test running (about 20 s)…'));
      const r = await api('/api/speedtest', { method: 'POST' });
      if (r.error) toast(L('Speedtest: ', 'Speed test: ') + r.error, true); else toast(`↓ ${r.down_mbps} Mbit/s · ↑ ${r.up_mbps} Mbit/s`);
    }
  } catch (e) { toast(e.message, true); }
}
async function showLogs(id, name) {
  const b = modal(`<h3>Logs: ${esc(name)}</h3><pre>${L('lade…', 'loading…')}</pre><div class="acts"><button class="btn" data-modal="cancel">${L('Schließen', 'Close')}</button></div>`, true);
  try {
    const r = await api(`/api/container/${encodeURIComponent(id)}/logs?tail=400`);
    const pre = $('pre', b); if (!pre) return;
    pre.textContent = r.logs || L('(keine Ausgabe)', '(no output)'); pre.scrollTop = pre.scrollHeight;
  } catch (e) { const pre = $('pre', b); if (pre) pre.textContent = e.message; }
}

document.addEventListener('click', (e) => {
  if ($('#palpop') && !e.target.closest('#palpop, #pal-btn')) palettePop(false);
  const sb = e.target.closest('.seg button');
  if (sb) {
    const g = sb.parentElement, btns = [...g.children];
    g.style.setProperty('--i', btns.indexOf(sb));
    btns.forEach((x) => { x.classList.toggle('on', x === sb); x.setAttribute('aria-pressed', String(x === sb)); });
    onSeg(g.dataset.seg, sb.dataset.v); return;
  }
  const a = e.target.closest('[data-act]');
  if (a) { e.stopPropagation(); doAction(a.dataset); return; }
  const go = e.target.closest('[data-go]');
  if (go) { location.hash = go.dataset.go; return; }
  if (e.target.closest('a,button,input,select,summary')) return;
  const row = e.target.closest('[data-toggle]');
  if (row) { const k = row.dataset.toggle; if (S.open.has(k)) S.open.delete(k); else S.open.add(k); forceUpdate(); }
});

/* ------------------------------------------------------------------ Gerüst */
const NAV = ['overview', 'cpu', 'memory', 'services', 'processes', 'network', 'unifi', 'storage', 'power', 'fans', 'stats', 'security', 'history', 'settings'];
const PALETTES = [['mono', L('Schwarz-Weiß', 'Black & white'), ['#121212', '#ffffff', '#d2d2cd']], ['pastel', L('Pastell', 'Pastel'), ['#a9d2f1', '#a7e1ca', '#f6b4a3', '#f1e08f']],
  ['ocean', L('Ozean', 'Ocean'), ['#9fcbef', '#9fdce0', '#173f5f']], ['sage', L('Salbei', 'Sage'), ['#bfe0c4', '#ece2a8', '#2f6b4f']]];
const dark = () => document.documentElement.dataset.theme === 'dark';
function buildDock() {
  $('#dock').innerHTML = `<a class="dock-btn logo-btn" href="#overview" aria-label="${L('NAS Pulse – Übersicht', 'NAS Pulse – Overview')}"><span class="logo-mark">${ico('logo')}</span></a><span class="sep"></span>
    ${NAV.map((k) => `<a class="dock-btn" href="#${k}" data-page="${k}" aria-label="${esc(PAGES[k].title)}">${ico(k)}<span class="tipr">${esc(PAGES[k].title)}</span><span class="cnt hidden"></span></a>`).join('')}
    <span class="sep"></span>
    <button class="dock-btn" data-act="ui:theme" id="theme-btn" aria-label="${L('Hell oder dunkel', 'Light or dark')}"></button>
    <button class="dock-btn" data-act="ui:palette" id="pal-btn" aria-expanded="false" aria-haspopup="true" aria-label="${L('Farben', 'Colors')}">${ico('palette')}<span class="tipr">${L('Farben', 'Colors')}</span></button>
    <button class="dock-btn" data-act="ui:logout" aria-label="${L('Abmelden', 'Sign out')}">${ico('logout')}<span class="tipr">${L('Abmelden', 'Sign out')}</span></button>`;
  themeBtn();
}
function themeBtn() { const b = $('#theme-btn'); if (b) b.innerHTML = `${ico(dark() ? 'sun' : 'moon')}<span class="tipr">${dark() ? L('Hell', 'Light') : L('Dunkel', 'Dark')}</span>`; }
function setTheme(theme, palette) {
  const r = document.documentElement;
  if (theme) r.dataset.theme = theme;
  if (palette) r.dataset.palette = palette;
  try { localStorage.setItem('np-theme', r.dataset.theme); localStorage.setItem('np-palette', r.dataset.palette); } catch { /* privat */ }
  themeBtn();
  requestAnimationFrame(() => Object.values(S.charts).forEach((c) => c.draw()));
  if (S.snap) PAGES[S.page].update(S.snap);
}
function palettePop(open) {
  let pop = $('#palpop');
  const btn = $('#pal-btn');
  if (!open) { pop?.remove(); btn?.setAttribute('aria-expanded', 'false'); return; }
  pop = document.createElement('div');
  pop.id = 'palpop'; pop.className = 'palette-pop float'; pop.setAttribute('role', 'menu');
  const cur = document.documentElement.dataset.palette;
  pop.innerHTML = PALETTES.map(([k, l, cols]) => `<button type="button" data-act="ui:pal" data-pal="${k}" aria-pressed="${k === cur}"><span class="swatch">${cols.map((c) => `<i style="background:${c}"></i>`).join('')}</span>${l}</button>`).join('');
  document.body.appendChild(pop);
  if (innerWidth > 860 && btn) { const r = btn.getBoundingClientRect(); pop.style.left = `${$("#dock").getBoundingClientRect().right + 14}px`; pop.style.top = `${Math.min(innerHeight - pop.offsetHeight - 12, r.top - 8)}px`; }
  btn?.setAttribute('aria-expanded', 'true');
}
function riseTitle(el, text) {
  let n = 0;
  el.setAttribute('aria-label', text);
  el.innerHTML = text.split(' ').map((w) => `<span class="w" aria-hidden="true">${[...w].map((c) => `<span class="c" style="--d:${n++}">${esc(c)}</span>`).join('')}</span>`).join(' ');
}
function render() {
  if (S.timer) { clearInterval(S.timer); S.timer = null; }
  const p = PAGES[S.page];
  riseTitle($('#page-title'), p.title);
  $('#page-sub').textContent = p.sub || '';
  document.title = `${p.title} · NAS Pulse`;
  document.querySelectorAll('#dock [data-page]').forEach((a) => { if (a.dataset.page === S.page) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current'); });
  $('#page').innerHTML = p.mount();
  $('#page').querySelectorAll('.panel, .kpis').forEach((el, i) => { el.classList.add('land'); el.style.setProperty('--i', Math.min(i + 2, 9)); });
  S.charts = {};
  if (p.init) p.init();
  if (S.snap) p.update(S.snap);
  window.scrollTo(0, 0);
}
function route() {
  const k = location.hash.slice(1);
  S.page = PAGES[k] ? k : 'overview';
  palettePop(false);
  render();
}
window.addEventListener('hashchange', route);
window.addEventListener('resize', () => { Object.values(S.charts).forEach((c) => c.draw()); palettePop(false); });

function onSeg(name, v) {
  if (name === 'hbm') { S.hbMetric = v; PAGES.overview.drawHours(); }
  else if (name === 'live') { S.live = v; if (S.snap) PAGES.overview.update(S.snap); }
  else if (name === 'scope') { S.scope = v; forceUpdate(); }
  else if (name === 'psort') { S.procSort = v; forceUpdate(); }
  else if (name === 'sp') { S.statP = v; PAGES.stats.load(); }
  else if (name === 'sm') { S.statM = v; PAGES.stats.draw(); }
  else if (name === 'range') { S.histRange = +v; PAGES.history.load(); }
  else if (name === 'frange') { S.fanRange = +v; PAGES.fans.loadHist(); }
}

function updateChrome(s) {
  const h = s.host || {};
  $('#host-name').textContent = h.name || 'Server';
  $('#host-av').textContent = (h.name || 'Server').slice(0, 2).toUpperCase();
  KIND.system = h.kind === 'linux' ? 'System' : 'Unraid';
  $('#host-line').textContent = [h.unraid ? 'Unraid ' + h.unraid : h.os || null, h.cpu_model?.replace(/\(R\)|\(TM\)|12th Gen |CPU /g, '').replace(/\s+/g, ' '), h.boot_ts ? L('läuft seit ', 'up ') + fmtDur(now() - h.boot_ts) : null, `${s.nprocs} ${L('Prozesse', 'processes')}`].filter(Boolean).join(' · ');
  $('#demo-banner').classList.toggle('hidden', !s.demo);
  setHtml($('#alerts-top'), (s.alerts || []).map((a) => { const l = a.level === 'crit' ? 'crit' : a.level === 'warn' ? 'warn' : 'info'; return `<span class="tag ${l}">${ico(SEV_IC[l])}${esc(a.title)}</span>`; }).join(''));
  const f = s.security?.findings || [];
  const setCnt = (page, n, warn) => { const el = $(`#dock [data-page="${page}"] .cnt`); if (!el) return; el.textContent = n; el.classList.toggle('hidden', !n); el.classList.toggle('warn', !!warn); };
  const sc = f.filter((x) => x.severity === 'crit').length;
  setCnt('security', sc || f.filter((x) => x.severity === 'warn').length, !sc);
  setCnt('overview', (s.insights || []).filter((i) => i.severity === 'crit').length);
  setCnt('unifi', (s.unifi?.summary?.down || []).length + (s.unifi?.enabled && s.unifi.ok === false ? 1 : 0));
}

function onSnap(s) {
  S.snap = s;
  const last = S.buf[S.buf.length - 1];
  if (!last || s.ts - last.t >= 1) {
    S.buf.push({ t: s.ts, cpu: s.cpu.total, mem: s.mem.percent, swap: s.mem.swap_total ? s.mem.swap_percent : null, iowait: s.cpu.iowait, temp: s.sensors.cpu_temp, pkg: s.power.cpu_package, ups: s.power.total_w, rx: s.net.rx_bps, tx: s.net.tx_bps });
    while (S.buf.length && S.buf[0].t < s.ts - 660) S.buf.shift();
  }
  updateChrome(s);
  try { PAGES[S.page].update(s); } catch (e) { console.error(e); }
}

// Live-Puffer aus der Datenbank auffüllen: beim Start (damit Kurven nicht leer beginnen) und nach jeder
// Unterbrechung (Verbindung weg, Tab/App im Hintergrund) – der Server hat in der Zeit weiter gespeichert.
async function seedBuf() {
  try {
    const K = { cpu: 'cpu', mem: 'mem', swap: 'swap', iowait: 'iowait', temp: 'cpu_temp', pkg: 'pkg_w', ups: 'ups_w', rx: 'net_rx', tx: 'net_tx' };
    const d = await api(`/api/history?keys=${Object.values(K).join(',')}&range=660`);
    const rows = new Map();
    for (const [f, k] of Object.entries(K)) for (const [ts, v] of d.series[k] || []) { if (!rows.has(ts)) rows.set(ts, { t: ts }); rows.get(ts)[f] = v; }
    // nur Werte übernehmen, die in ein Loch fallen: kein Live-Wert näher als 6 s
    const live = S.buf.map((x) => x.t), near = (t) => {
      let lo = 0, hi = live.length;
      while (lo < hi) { const m = (lo + hi) >> 1; if (live[m] < t) lo = m + 1; else hi = m; }
      return (lo < live.length && live[lo] - t < 6) || (lo > 0 && t - live[lo - 1] < 6);
    };
    const add = [...rows.values()].filter((r) => !near(r.t));
    if (!add.length) return;
    const cut = now() - 660;
    S.buf = [...S.buf, ...add].filter((x) => x.t >= cut).sort((x, y) => x.t - y.t);
    if (S.snap) PAGES[S.page].update(S.snap);
  } catch (e) { console.warn('Verlauf nicht geladen', e); }
}
let seedT = null;
const reseed = () => { clearTimeout(seedT); seedT = setTimeout(seedBuf, 1500); };
document.addEventListener('visibilitychange', () => { if (!document.hidden) reseed(); });

function connect() {
  const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}${S.server ? `/r/${S.server}` : ''}/ws`);
  S.ws = ws;
  ws.onopen = () => { S.retry = 1000; $('#conn span').textContent = 'live'; $('#conn').classList.add('on'); if (S.buf.length) reseed(); };
  ws.onmessage = (e) => onSnap(JSON.parse(e.data));
  ws.onclose = (e) => {
    $('#conn span').textContent = L('getrennt – verbinde neu…', 'disconnected – reconnecting…'); $('#conn').classList.remove('on');
    if (e.code === 4401) return showLogin();
    if (e.code === 4404) return SERVERS.switchTo('');
    if (e.code === 4502) $('#conn span').textContent = L(`${curServer()?.name || 'Server'} nicht erreichbar – versuche erneut…`, `${curServer()?.name || 'Server'} unreachable – retrying…`);
    setTimeout(connect, S.retry); S.retry = Math.min(15000, S.retry * 1.6);
  };
}

/* ------------------------------------------------------------------ Login & Start */
function showLogin(hint) {
  if (S.ws) { S.ws.onclose = null; S.ws.close(); S.ws = null; }
  $('#app').classList.add('hidden'); $('#login').classList.remove('hidden');
  if (hint) $('#login-hint').classList.remove('hidden');
  $('#login-pw').focus();
}
$('#login-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  $('#login-err').textContent = '';
  try {
    await api('/api/login', { method: 'POST', body: { password: $('#login-pw').value } });
    $('#login-pw').value = '';
    start();
  } catch (err) { $('#login-err').textContent = err.message; }
});

async function start() {
  $('#login').classList.add('hidden'); $('#app').classList.remove('hidden');
  buildDock(); route(); connect(); seedBuf();
  SERVERS.refresh(); clearInterval(S.srvT); S.srvT = setInterval(() => SERVERS.refresh(), 60000);
}
// Statische Texte aus index.html (dort Deutsch) für Englisch ersetzen
function staticTexts() {
  if (LANG !== 'en') return;
  const set = (sel, fn) => { const el = $(sel); if (el) fn(el); };
  set('#login-sub', (el) => { el.textContent = 'Monitoring for your server'; });
  set('#login-pw', (el) => { el.setAttribute('placeholder', 'Password'); el.setAttribute('aria-label', 'Password'); });
  set('#login-form button[type="submit"]', (el) => { el.textContent = 'Sign in'; });
  set('#login-hint', (el) => { el.innerHTML = 'No password of your own set: the automatically generated password is in the container log (Unraid: Docker → NAS-Pulse → Logs, otherwise <code>docker logs nas-pulse</code>) and in the file <code>initial_password.txt</code> in the data folder.'; });
  set('#dock', (el) => { el.setAttribute('aria-label', 'Sections'); });
  set('#host-btn', (el) => { el.setAttribute('title', 'Switch server'); });
  set('#conn span', (el) => { el.textContent = 'connecting…'; });
  set('#demo-banner', (el) => { el.innerHTML = 'Demo mode: sample data is being shown. Start it on the server without <code>NP_DEMO</code>.'; });
  set('a[href="/source"]', (el) => { el.textContent = 'Source code'; });
}
staticTexts();
document.querySelectorAll('[data-icon]').forEach((el) => { el.innerHTML = ico(el.dataset.icon); });
(async () => {
  try {
    const me = await (await fetch('/api/me', { credentials: 'same-origin', headers: { 'X-NP-Lang': LANG } })).json();
    if ('lang' in me) adoptLang(me.lang);
    if (me.version) document.getElementById('app-version').textContent = `v${me.version}`;
    S.localName = me.name || '';
    if (me.auth) start(); else showLogin(me.password_generated);
  } catch { showLogin(); }
})();
