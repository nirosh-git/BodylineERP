/**
 * Bodyline Studio – App-Rahmen: Befehlspalette, Theme, Live-Zähler, Toasts
 */
(function () {
  'use strict';

  const $ = (sel, root = document) => root.querySelector(sel);
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const icon = (name, cls = '') => `<svg class="bl-icon ${cls}" aria-hidden="true"><use href="#i-${name}"/></svg>`;
  const norm = (s) => String(s || '').toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '');

  /* ── Theme ─────────────────────────────────────────────────────────── */
  function setTheme(t) {
    document.documentElement.dataset.theme = t;
    try { localStorage.setItem('bl-theme', t); } catch (e) { /* privat */ }
  }
  $('#theme-toggle')?.addEventListener('click', () => {
    setTheme(document.documentElement.dataset.theme === 'light' ? 'dark' : 'light');
  });

  /* ── Toasts ────────────────────────────────────────────────────────── */
  window.blToast = function (text, tone = '') {
    const box = $('#toasts');
    if (!box) return;
    const el = document.createElement('div');
    el.className = `bl-toast ${tone ? 'is-' + tone : ''}`;
    el.setAttribute('role', 'status');
    const ic = tone === 'success' ? 'check-circle' : tone === 'danger' ? 'x-circle' : 'info';
    el.innerHTML = `${icon(ic)}<div>${esc(text)}</div>`;
    box.appendChild(el);
    setTimeout(() => { el.style.transition = 'opacity .15s'; el.style.opacity = '0'; setTimeout(() => el.remove(), 160); }, 4000);
  };

  /* ── Live-Zähler "im Studio" ───────────────────────────────────────── */
  function updatePresent() {
    const el = $('#present-count');
    if (!el) return;
    fetch('/checkin/present-count').then((r) => r.json()).then((d) => {
      if (String(el.textContent) !== String(d.count)) el.textContent = d.count;
    }).catch(() => {});
  }
  if ($('#present-count')) { updatePresent(); setInterval(updatePresent, 30000); }

  /* ── Befehlspalette ────────────────────────────────────────────────── */
  const modalEl = $('#cmdk');
  if (!modalEl) return;
  const input = $('#cmdk-input');
  const list = $('#cmdk-list');
  const commands = JSON.parse($('#cmdk-data')?.textContent || '[]');
  const modal = new bootstrap.Modal(modalEl);
  let items = [];
  let active = 0;
  let searchSeq = 0;
  let members = [];

  function open() { modal.show(); }
  modalEl.addEventListener('shown.bs.modal', () => { input.value = ''; members = []; render(); input.focus(); });

  document.addEventListener('click', (e) => { if (e.target.closest('[data-cmdk-open]')) { e.preventDefault(); open(); } });
  document.addEventListener('keydown', (e) => {
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName) || document.activeElement?.isContentEditable;
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); open(); }
    else if (e.key === '/' && !typing && !modalEl.classList.contains('show')) { e.preventDefault(); open(); }
  });

  function score(cmd, q) {
    if (!q) return 1;
    const hay = norm(cmd.t + ' ' + (cmd.s || '') + ' ' + (cmd.k || ''));
    const words = norm(q).split(/\s+/).filter(Boolean);
    let s = 0;
    for (const w of words) { const i = hay.indexOf(w); if (i < 0) return 0; s += i === 0 ? 3 : 1; }
    if (norm(cmd.t).startsWith(norm(q))) s += 5;
    return s;
  }

  function render() {
    const q = input.value.trim();
    const cmds = commands.map((c) => ({ c, s: score(c, q) })).filter((x) => x.s > 0)
      .sort((a, b) => b.s - a.s).map((x) => x.c);
    const shown = q ? cmds.slice(0, 8) : cmds.filter((c) => c.g !== 'Seiten').concat(cmds.filter((c) => c.g === 'Seiten').slice(0, 5));
    items = [];
    let html = '';
    if (members.length) {
      html += '<div class="bl-cmdk-group">Mitglieder</div>';
      for (const m of members) {
        const av = m.photo_path
          ? `<span class="bl-avatar sm"><img src="/${esc(m.photo_path)}" alt=""></span>`
          : `<span class="bl-avatar sm">${esc((m.name || '?').split(' ').map((p) => p[0]).join('').slice(0, 2).toUpperCase())}</span>`;
        html += item(av, m.name, m.kundennummer ? 'Nr. ' + m.kundennummer : 'Mitglied', '/members/' + m.id);
      }
    }
    let group = '';
    for (const c of shown) {
      if (c.g !== group) { group = c.g; html += `<div class="bl-cmdk-group">${esc(group)}</div>`; }
      html += item(`<span class="bl-cmdk-ico">${icon(c.i)}</span>`, c.t, c.s || '', c.u, c.x);
    }
    if (!html) html = `<div class="bl-cmdk-empty">Nichts gefunden für „${esc(q)}“.</div>`;
    list.innerHTML = html;
    items = Array.from(list.querySelectorAll('.bl-cmdk-item'));
    active = 0;
    highlight();
  }

  function item(lead, title, sub, url, newTab) {
    return `<a class="bl-cmdk-item" role="option" href="${esc(url)}"${newTab ? ' target="_blank" rel="noopener"' : ''}>
      ${lead}<span class="flex-grow-1 min-w-0"><span class="d-block text-truncate">${esc(title)}</span>${sub ? `<small class="text-truncate">${esc(sub)}</small>` : ''}</span>
      ${icon('arrow-right', 'bl-icon-sm text-muted')}</a>`;
  }

  function highlight() {
    items.forEach((el, i) => el.setAttribute('aria-selected', i === active ? 'true' : 'false'));
    items[active]?.scrollIntoView({ block: 'nearest' });
  }

  let t;
  input.addEventListener('input', () => {
    render();
    clearTimeout(t);
    const q = input.value.trim();
    if (q.length < 2) { if (members.length) { members = []; render(); } return; }
    t = setTimeout(() => {
      const seq = ++searchSeq;
      fetch('/members/api/search?q=' + encodeURIComponent(q)).then((r) => r.json()).then((data) => {
        if (seq !== searchSeq) return;
        members = Array.isArray(data) ? data.slice(0, 6) : [];
        render();
      }).catch(() => {});
    }, 140);
  });

  input.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); active = Math.min(active + 1, items.length - 1); highlight(); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); active = Math.max(active - 1, 0); highlight(); }
    else if (e.key === 'Enter') { e.preventDefault(); items[active]?.click(); }
  });
})();

/* Ganze Tabellenzeile klickbar: <tr data-href="/members/2"> (Links/Buttons in der Zeile behalten Vorrang) */
document.addEventListener('click', function (e) {
  const row = e.target.closest('tr[data-href]');
  if (!row || e.target.closest('a, button, input, select, label, form')) return;
  if (window.getSelection && String(window.getSelection())) return;
  window.location.href = row.dataset.href;
});
