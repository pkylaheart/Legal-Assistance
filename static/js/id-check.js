/* ID check: Scan / Upload tabs and one real file picker per side (front, back).
   "Scan" opens the phone camera (capture), "Upload" opens the file chooser. The server checks everything again (core/forms.py IdForm). */
(function () {
  var form = document.getElementById('idf');
  if (!form) return;
  var how = document.getElementById('id-how');
  var tabs = form.querySelectorAll('.bk-tab');
  var sel = document.getElementById('idt');
  var idtErr = document.getElementById('idt-err'), shotsErr = document.getElementById('shots-err');
  var shots = form.querySelectorAll('.bk-shot');
  var MAX = 5 * 1024 * 1024;

  function paint() {
    var scan = how.value === 'scan';
    tabs.forEach(function (t) { t.classList.toggle('on', t.dataset.how === how.value); });
    document.getElementById('how-scan').hidden = !scan;
    document.getElementById('how-upload').hidden = scan;
    shots.forEach(function (box) {
      var input = box.querySelector('input[type=file]'), btn = box.querySelector('.bk-shot-btn');
      var f = input.files && input.files[0];
      if (scan) input.setAttribute('capture', 'environment'); else input.removeAttribute('capture');
      box.classList.toggle('done', !!f);
      box.querySelector('.bk-tick').hidden = !f;
      box.querySelector('.bk-fname').textContent = f ? ' ' + f.name : '';
      btn.textContent = scan ? (f ? 'Scan again' : 'Scan') : (f ? 'Change' : 'Upload');
    });
  }
  tabs.forEach(function (t) { t.addEventListener('click', function () { how.value = t.dataset.how; paint(); }); });
  shots.forEach(function (box) {
    var input = box.querySelector('input[type=file]');
    box.querySelector('.bk-shot-btn').addEventListener('click', function () { input.click(); });
    input.addEventListener('change', function () {
      var f = input.files[0];
      if (f && f.size > MAX) { input.value = ''; shotsErr.textContent = 'That file is too big. The limit is 5 MB.'; }
      else shotsErr.textContent = '';
      paint();
    });
  });
  sel.addEventListener('change', function () { idtErr.textContent = ''; });
  form.addEventListener('submit', function (e) {
    if (!sel.value) { e.preventDefault(); idtErr.textContent = 'Please choose your ID type.'; return; }
    var missing = Array.prototype.filter.call(shots, function (b) { return !b.querySelector('input[type=file]').files.length; });
    if (missing.length) {
      e.preventDefault();
      shotsErr.textContent = missing.length === 2 ? 'Please add a photo of the front and back of your ID.'
        : 'Please add a photo of the ' + missing[0].dataset.side + ' of your ID.';
    }
  });
  paint();
})();
