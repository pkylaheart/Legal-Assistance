/* Keeps a page in step with the database without a reload.
   Every 4 seconds the page asks /live/pulse/ for a short code that changes whenever site data changes. Only when it
   changes is the page re-fetched and the parts marked data-live="name" swapped in (plus a full check every 60 seconds).
   Parts also marked data-live-reload reload the whole page instead (never while someone is typing). A part is left alone while someone is typing in it or a dialog is open, so no
   half-written text or open form is ever lost. Staff buttons inside a swapped part are wired up again. */
(function () {
  if (!document.querySelector('[data-live]')) return;
  var PULSE = 4000, FULL = 60000, busy = false, last = null;
  var baseTitle = document.title.replace(/^\(\d+\)\s*/, '');

  function wire(root) {
    root.querySelectorAll('form[data-confirm]').forEach(function (f) {
      f.addEventListener('submit', function (e) { if (!window.confirm(f.dataset.confirm)) e.preventDefault(); });
    });
    root.querySelectorAll('[data-dialog]').forEach(function (b) {
      b.addEventListener('click', function () { var d = document.getElementById(b.dataset.dialog); if (d) d.showModal(); });
    });
    root.querySelectorAll('dialog.staff-dialog').forEach(function (d) {
      d.addEventListener('click', function (e) { if (e.target === d) d.close(); });
      d.querySelectorAll('[data-close]').forEach(function (c) { c.addEventListener('click', function () { d.close(); }); });
    });
  }

  function typing() {   // any field on the page with unsaved changes
    return [].some.call(document.querySelectorAll('input, textarea, select'), changed);
  }

  function changed(el) {
    if (el.tagName === 'SELECT') return [].some.call(el.options, function (o) { return o.selected !== o.defaultSelected; });
    if (el.type === 'checkbox' || el.type === 'radio') return el.checked !== el.defaultChecked;
    return el.type !== 'hidden' && el.type !== 'file' && el.value !== el.defaultValue;
  }

  function busyInside(node) {
    var a = document.activeElement;
    return (a && node.contains(a) && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName)) || !!node.querySelector('dialog[open]') ||
      [].some.call(node.querySelectorAll('input, textarea, select'), changed);
  }

  function swap(oldEl, newEl) {
    if (oldEl.innerHTML === newEl.innerHTML || busyInside(oldEl)) return;
    var keepEnd = oldEl.dataset.liveScroll === 'end' && oldEl.scrollHeight - oldEl.scrollTop - oldEl.clientHeight < 80;
    var top = oldEl.scrollTop;
    oldEl.innerHTML = newEl.innerHTML;
    oldEl.scrollTop = keepEnd ? oldEl.scrollHeight : top;
    wire(oldEl);
    oldEl.dispatchEvent(new CustomEvent('live:swap', { bubbles: true }));
  }

  function tick() {
    if (busy || document.hidden || document.querySelector('dialog[open]')) return;
    busy = true;
    fetch(location.href, { credentials: 'same-origin', headers: { 'X-Requested-With': 'live-refresh' } })
      .then(function (r) {
        if (!r.ok || (r.redirected && new URL(r.url).pathname !== location.pathname)) throw new Error('signed out');
        return r.text();
      })
      .then(function (html) {
        var doc = new DOMParser().parseFromString(html, 'text/html');
        var reload = false;
        document.querySelectorAll('[data-live]').forEach(function (oldEl) {
          var fresh = doc.querySelector('[data-live="' + oldEl.dataset.live + '"]');
          if (oldEl.hasAttribute('data-live-reload')) {
            // Reload regions: the first check saves a copy; reload the page when it changes or disappears.
            var now = fresh ? fresh.innerHTML : null;
            if (!('base' in oldEl)) oldEl.base = now;
            else if (now !== oldEl.base) reload = true;
            return;
          }
          if (fresh) swap(oldEl, fresh);
        });
        if (reload && !typing()) { location.reload(); return; }
        var side = doc.querySelector('[data-total]');
        if (side) {
          var n = parseInt(side.dataset.total, 10) || 0;
          document.title = (n ? '(' + n + ') ' : '') + baseTitle;
        }
      })
      .catch(function () {})
      .then(function () { busy = false; });
  }

  function pulse() {
    if (document.hidden) return;
    fetch('/live/pulse/', { credentials: 'same-origin' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) { if (d && d.v !== last && !busy) { last = d.v; tick(); } })
      .catch(function () {});
  }

  setInterval(pulse, PULSE);
  setInterval(tick, FULL);
  document.addEventListener('visibilitychange', function () { if (!document.hidden) pulse(); });
  pulse();
})();
