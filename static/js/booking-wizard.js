/* Booking: 4 steps (day, time, how to meet, concern). Texts and checks follow the prototype.
   The server validates everything again (core/forms.py BookingForm) and sends us back to the first bad step. */
(function () {
  var form = document.getElementById('bkf');
  if (!form) return;
  var cal = JSON.parse(document.getElementById('bk-cal').textContent);
  var init = JSON.parse(document.getElementById('bk-init').textContent);
  var moving = !!window.BK_MOVING;

  var MON = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  var MON3 = MON.map(function (m) { return m.slice(0, 3); });
  var WD = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  var TITLES = [['Pick a day', 'Choose an open day on the calendar.'], ['Pick a time', 'Choose a time that works for you.'],
                ['How do you want to meet?', 'Meet at her office or by video call.'], ['Tell us your concern', 'A short note helps Atty. Shine prepare.']];
  var MODE_NAME = { 'In person': 'Face to face', 'Online (video call)': 'Online' };

  var $ = function (id) { return document.getElementById(id); };
  var fDate = $('f-date'), fTime = $('f-time'), fMode = $('f-mode');
  var panels = form.querySelectorAll('.bk-panel'), bars = document.querySelectorAll('.bk-bar span');
  var loose = $('bk-loose');

  function parse(iso) { var p = iso.split('-'); return new Date(+p[0], +p[1] - 1, +p[2]); }
  function iso(y, m, d) { return y + '-' + (m < 9 ? '0' : '') + (m + 1) + '-' + (d < 10 ? '0' : '') + d; }
  function dLabel(i) { var d = parse(i); return WD[d.getDay()] + ', ' + MON3[d.getMonth()] + ' ' + d.getDate(); }
  function span(t) {
    if (!t) return '';
    var a = t.split(' '), hm = a[0].split(':'), h = +hm[0], ap = a[1];
    return t + ' – ' + (h === 12 ? 1 : h + 1) + ':' + hm[1] + ' ' + (h === 11 ? (ap === 'AM' ? 'PM' : 'AM') : ap);
  }
  function endOf(t) { return span(t).split(' – ')[1]; }
  function okDay(i) { var x = cal.days[i]; return !!x && (x.s === 'open' || x.s === 'few'); }

  var st = { step: init.step || 0, date: init.date || '', time: init.time || '', mode: init.mode || 'In person' };
  if (st.date && !okDay(st.date) && init.step !== 0 && !(cal.days[st.date])) st.date = '';
  var first = parse(cal.today), last = parse(Object.keys(cal.days).sort().pop());
  var view = parse(st.date && cal.days[st.date] ? st.date : cal.today); view.setDate(1);
  var minMonth = new Date(first.getFullYear(), first.getMonth(), 1), maxMonth = new Date(last.getFullYear(), last.getMonth(), 1);

  function err(name, text) {
    var box = form.querySelector('[data-err="' + name + '"]');
    if (box) box.textContent = text || '';
  }
  function clearErrs() { form.querySelectorAll('[data-err]').forEach(function (b) { b.textContent = ''; }); loose.textContent = ''; }

  function drawDays() {
    $('bk-month').textContent = MON[view.getMonth()] + ' ' + view.getFullYear();
    $('bk-prev').disabled = view <= minMonth; $('bk-next').disabled = view >= maxMonth;
    var grid = $('bk-days'); grid.textContent = '';
    for (var i = 0; i < view.getDay(); i++) grid.appendChild(document.createElement('span'));
    var n = new Date(view.getFullYear(), view.getMonth() + 1, 0).getDate();
    for (var d = 1; d <= n; d++) {
      var key = iso(view.getFullYear(), view.getMonth(), d), info = cal.days[key];
      var b = document.createElement('button'); b.type = 'button'; b.textContent = d; b.className = 'bk-day';
      b.setAttribute('aria-label', dLabel(key));
      var state = info ? info.s : 'past';
      b.classList.add('s-' + state);
      if (!okDay(key)) { b.disabled = true; if (state === 'full') b.title = 'Fully booked'; if (state === 'holiday' || state === 'closed') b.title = 'Closed'; }
      if (cal.mine.indexOf(key) > -1) b.classList.add('mine');
      if (key === st.date) b.classList.add('sel');
      (function (k) { b.addEventListener('click', function () {
        if (st.date !== k) { st.date = k; st.time = ''; }
        fDate.value = st.date; fTime.value = ''; err('bDay', ''); drawDays();
      }); })(key);
      grid.appendChild(b);
    }
  }
  function drawSlots() {
    $('bk-daylabel').textContent = st.date ? dLabel(st.date) : '';
    var box = $('bk-slots'); box.textContent = '';
    var times = (cal.days[st.date] && cal.days[st.date].t) || [];
    times.forEach(function (t) {
      var b = document.createElement('button'); b.type = 'button'; b.className = 'bk-slot' + (t === st.time ? ' sel' : '');
      var s1 = document.createElement('b'); s1.textContent = t; var s2 = document.createElement('span'); s2.textContent = 'until ' + endOf(t);
      b.appendChild(s1); b.appendChild(s2);
      b.addEventListener('click', function () { st.time = t; fTime.value = t; err('bTime', ''); drawSlots(); });
      box.appendChild(b);
    });
  }
  function drawModes() {
    form.querySelectorAll('.bk-mode').forEach(function (b) { b.classList.toggle('sel', b.dataset.mode === st.mode); });
    fMode.value = st.mode;
  }
  function drawSummary() {
    $('sum-day').textContent = st.date ? dLabel(st.date) : '';
    $('sum-time').textContent = span(st.time);
    $('sum-mode').textContent = MODE_NAME[st.mode] || st.mode;
    var online = st.mode.indexOf('Online') === 0;
    $('bring-title').textContent = online ? 'How the online meeting works' : "Don't forget to bring";
    $('bring-text').textContent = online
      ? 'Once staff confirm, the video call link is sent to your Messages 1 hour before your appointment. A Join button also shows on your appointment card.'
      : '1 valid ID (original + photocopy) and any papers about your concern.';
  }
  function show(step) {
    st.step = step;
    panels.forEach(function (p) { p.hidden = +p.dataset.step !== step; });
    bars.forEach(function (b, i) { b.classList.toggle('on', i <= step); });
    $('bk-stepno').textContent = 'Step ' + (step + 1) + ' of 4';
    $('bk-title').textContent = TITLES[step][0]; $('bk-sub').textContent = TITLES[step][1];
    $('bk-b').style.visibility = step > 0 ? 'visible' : 'hidden';
    $('bk-n').hidden = step === 3; $('bk-send').hidden = step !== 3;
    if (step === 0) drawDays();
    if (step === 1) drawSlots();
    if (step === 2) drawModes();
    if (step === 3) drawSummary();
    loose.textContent = '';
  }

  form.querySelectorAll('.bk-mode').forEach(function (b) {
    b.addEventListener('click', function () { st.mode = b.dataset.mode; err('bMode', ''); drawModes(); });
  });
  $('bk-prev').addEventListener('click', function () { if (view > minMonth) { view.setMonth(view.getMonth() - 1); drawDays(); } });
  $('bk-next').addEventListener('click', function () { if (view < maxMonth) { view.setMonth(view.getMonth() + 1); drawDays(); } });
  $('bk-b').addEventListener('click', function () { if (st.step > 0) { clearErrs(); show(st.step - 1); } });
  $('bk-n').addEventListener('click', function () {
    if (st.step === 0 && !okDay(st.date)) return err('bDay', 'Please pick an open day first.');
    if (st.step === 1 && !st.time) return err('bTime', 'Please pick a time first.');
    clearErrs(); show(st.step + 1);
  });
  form.addEventListener('submit', function (e) {
    if (!okDay(st.date)) { e.preventDefault(); show(0); return err('bDay', 'Please pick an open day first.'); }
    if (!st.time) { e.preventDefault(); show(1); return err('bTime', 'Please pick a time first.'); }
    if (!moving && !$('bc').value.trim()) { e.preventDefault(); show(3); return err('bc', 'Tell us briefly what your concern is.'); }
    $('bk-send').disabled = true;   // one click = one request
  });
  $('bc').addEventListener('input', function () { err('bc', ''); });

  // Staff closed a day or blocked a time: live-refresh swapped in new calendar data, so redraw it.
  document.addEventListener('live:swap', function (e) {
    if (e.target.dataset.live !== 'bkcal') return;
    cal = JSON.parse(document.getElementById('bk-cal').textContent);
    if (st.date && !okDay(st.date)) { st.date = ''; st.time = ''; }
    if (st.time && ((cal.days[st.date] || {}).t || []).indexOf(st.time) < 0) st.time = '';
    fDate.value = st.date; fTime.value = st.time;
    if (st.step === 0) drawDays();
    if (st.step === 1) drawSlots();
  });

  fDate.value = st.date; fTime.value = st.time; fMode.value = st.mode;
  show(st.step);
})();
