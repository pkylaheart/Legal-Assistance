/* Staff analytics: draws the page from one JSON object and refreshes it from the server.
   Everything typed by citizens (like a town name) is written with textContent, never innerHTML. */
(function () {
  var form = document.getElementById('ana-form');
  if (!form) return;
  var feed = form.dataset.feed;
  var select = document.getElementById('ana-range');
  var live = document.getElementById('ana-live');
  var data = JSON.parse(document.getElementById('ana-data').textContent);
  var trendChart = null, kindChart = null;
  var COLORS = ['#4a1a6b', '#fdcf08', '#e6007e'];

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  }

  function hoursText(h) {
    if (h < 1) return Math.max(1, Math.round(h * 60)) + ' minutes';
    if (h < 48) return h + ' hours';
    return Math.round(h / 24) + ' days';
  }

  function summary(d) {
    var box = document.getElementById('ana-summary');
    box.textContent = '';
    if (!d.total) { box.textContent = 'No requests from ' + d.since + ' until today.'; return; }
    var parts = [];
    var first = el('span');
    first.appendChild(el('b', null, d.total + ' request' + (d.total === 1 ? '' : 's')));
    var tail = ' since ' + d.since;
    if (d.previous_total !== null && d.previous_total !== undefined) {
      var diff = d.total - d.previous_total;
      tail += ' (' + (diff === 0 ? 'same as' : Math.abs(diff) + (diff > 0 ? ' more than' : ' fewer than')) + ' the period before)';
    }
    first.appendChild(document.createTextNode(tail));
    parts.push(first);
    parts.push(el('span', null, d.resolved_pct + '% resolved'));
    parts.push(el('span', null, d.avg_reply_hours === null ? 'no first replies yet' : 'first reply in ' + hoursText(d.avg_reply_hours) + ' on average'));
    parts.push(el('span', null, d.rating_avg === null ? 'no citizen ratings yet' : 'rated ' + d.rating_avg + ' / 5 by ' + d.rating_count + ' citizen' + (d.rating_count === 1 ? '' : 's')));
    parts.forEach(function (p, i) { if (i) box.appendChild(document.createTextNode(' · ')); box.appendChild(p); });
  }

  function bars(id, rows, alt) {
    var host = document.getElementById(id);
    host.textContent = '';
    if (!rows.length) { host.appendChild(el('p', 'muted', 'No requests in this period.')); return; }
    var total = rows.reduce(function (s, r) { return s + r[1]; }, 0);
    var top = rows[0][1];
    rows.forEach(function (r) {
      var row = el('div', 'bar-row');
      row.appendChild(el('span', null, r[0]));
      var track = el('span', 'bar-track');
      var bar = el('span', 'bar' + (alt ? ' ana-bar-alt' : ''));
      bar.style.display = 'block';
      bar.style.width = Math.max(3, Math.round(r[1] * 100 / top)) + '%';
      track.appendChild(bar);
      row.appendChild(track);
      row.appendChild(el('b', null, r[1] + ' (' + Math.round(r[1] * 100 / total) + '%)'));
      host.appendChild(row);
    });
  }

  function charts(d) {
    var unit = d.trend.unit;
    document.getElementById('ana-trend-sub').textContent =
      'Per ' + unit + (unit === 'week' ? ' (starting Monday)' : '') + ' · ' + d.label.toLowerCase();
    if (window.Chart) {
      if (!trendChart) {
        trendChart = new Chart(document.getElementById('ana-trend'), {
          type: 'line',
          data: { labels: [], datasets: [{ label: 'Requests', data: [], borderColor: COLORS[0], backgroundColor: 'rgba(74,26,107,.12)', fill: true, tension: .3 }] },
          options: { plugins: { legend: { display: false } }, scales: { y: { beginAtZero: true, ticks: { precision: 0 } }, x: { ticks: { maxTicksLimit: 8 } } } }
        });
      }
      trendChart.data.labels = d.trend.labels;
      trendChart.data.datasets[0].data = d.trend.counts;
      trendChart.update();

      var canvas = document.getElementById('ana-kinds');
      var empty = !d.kinds.length;
      canvas.classList.toggle('hidden', empty);
      document.getElementById('ana-kinds-empty').classList.toggle('hidden', !empty);
      if (!kindChart) {
        kindChart = new Chart(canvas, {
          type: 'doughnut',
          data: { labels: [], datasets: [{ data: [], backgroundColor: COLORS }] },
          options: { plugins: { legend: { position: 'bottom' } } }
        });
      }
      kindChart.data.labels = d.kinds.map(function (k) { return k[0]; });
      kindChart.data.datasets[0].data = d.kinds.map(function (k) { return k[1]; });
      kindChart.update();
    }
  }

  function draw(d) {
    data = d;
    summary(d);
    bars('ana-areas', d.areas, false);
    bars('ana-cities', d.cities, true);
    charts(d);
    live.textContent = 'Updated ' + d.updated;
  }

  function refresh() {
    return fetch(feed + '?range=' + encodeURIComponent(select.value), { credentials: 'same-origin', headers: { 'Accept': 'application/json' } })
      .then(function (r) {
        var json = (r.headers.get('content-type') || '').indexOf('application/json') !== -1;
        if (!r.ok || !json) throw new Error('signed out');
        return r.json();
      })
      .then(draw)
      .catch(function () { live.textContent = 'Could not refresh. Reload the page or sign in again.'; });
  }

  // Changing the period updates the page in place; the form still works as a normal link without JavaScript.
  select.addEventListener('change', function () {
    history.replaceState(null, '', '?range=' + encodeURIComponent(select.value));
    refresh();
  });
  form.addEventListener('submit', function (e) { e.preventDefault(); select.dispatchEvent(new Event('change')); });

  // New requests show up without reloading: refresh every minute while the tab is open.
  setInterval(function () { if (!document.hidden) refresh(); }, 60000);
  document.addEventListener('visibilitychange', function () { if (!document.hidden) refresh(); });

  draw(data);
  if (!window.Chart) window.addEventListener('load', function () { charts(data); });
})();
