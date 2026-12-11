/* Announcements page (prototype): the banner changes every 3 seconds, the dots pick one, and the full text shows below.
   All text is added with textContent, so nothing can run as HTML. */
(function () {
  var data = document.getElementById('ann-data'); if (!data) return;
  var items = JSON.parse(data.textContent || '[]'); if (!items.length) return;
  var $ = function (id) { return document.getElementById(id); };
  var hero = $('ann-hero'), dots = $('ann-dots').querySelectorAll('button'), idx = 0;

  function show(i) {
    idx = ((i % items.length) + items.length) % items.length;
    var a = items[idx];
    hero.style.setProperty('--ann-img', "url('" + a.img + "')");
    $('ann-meta').textContent = a.type + ' \u00b7 ' + a.date;
    $('ann-title').textContent = a.title; $('ann-body').textContent = a.body;
    $('ann-fdate').textContent = a.date;
    var t = $('ann-ftype'); t.textContent = a.type; t.style.color = a.color;
    $('ann-ftitle').textContent = a.title;
    var paras = $('ann-paras'); paras.textContent = '';
    a.paras.forEach(function (x) { var p = document.createElement('p'); p.textContent = x; paras.appendChild(p); });
    var det = $('ann-details'); det.textContent = '';
    a.details.forEach(function (r) {
      var row = document.createElement('div'), k = document.createElement('span'), v = document.createElement('span');
      k.textContent = r.k; v.textContent = r.v; row.appendChild(k); row.appendChild(v); det.appendChild(row);
    });
    dots.forEach(function (d, n) { d.classList.toggle('on', n === idx); });
  }
  dots.forEach(function (d, n) { d.addEventListener('click', function () { show(n); }); });
  if (items.length > 1 && !(window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches)) {
    setInterval(function () { show(idx + 1); }, 3000);
  }
})();
