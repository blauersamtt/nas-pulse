// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 zerokool
// Farbschema vor dem ersten Zeichnen setzen (kein Aufblitzen). Wird von index.html im <head> geladen.
(function () {
  var r = document.documentElement, t = null, p = null;
  try { t = localStorage.getItem('np-theme'); p = localStorage.getItem('np-palette'); } catch (e) { /* privat */ }
  r.dataset.theme = t || (window.matchMedia && matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
  r.dataset.palette = p || 'mono';
})();
