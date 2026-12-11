/* Ask a question / File a complaint: 3-step form.
   The first four functions are copied unchanged from the design prototype (Proposed.dc.html),
   so the browser and core/textcheck.py apply the same rules. The server still checks everything. */
(function () {
const junkWord = (w) => { const x = w.toLowerCase().replace(/[^a-z]/g, ''); if (x.length < 4) return false; return !/[aeiouy]/.test(x) || /[^aeiouy]{5,}/.test(x) || /(.)\1{3,}/.test(x) || /(asdf|sdfg|dfgh|fghj|ghjk|hjkl|qwer|wert|erty|rtyu|zxcv|xcvb|cvbn|vbnm|jkjk|fdfg|gdfg|dgdf)/.test(x); };
const isGibberish = (t, minWords) => { const words = (t || '').trim().split(/\s+/).filter(Boolean); if (words.length < (minWords || 1)) return true; const long = words.filter((w) => w.replace(/[^a-z]/gi, '').length >= 4); const bad = long.filter(junkWord).length; return bad > 0 && (bad / Math.max(long.length, 1) >= 0.25 || words.length <= 2 || long.some((w) => w.length >= 10 && junkWord(w))); };
const BAD_WORDS = ['fuck', 'fck', 'fuk', 'shit', 'bitch', 'asshole', 'bastard', 'dick', 'cunt', 'motherfucker', 'putang', 'putangina', 'puta', 'tangina', 'tang ina', 'gago', 'gaga', 'tarantado', 'ulol', 'ulul', 'bobo', 'tanga', 'leche', 'pakyu', 'pakshet', 'punyeta', 'hayop ka', 'kupal', 'inutil', 'bwisit', 'buwisit', 'yawa', 'pisti', 'lintik'];
const isRude = (t) => { const x = ' ' + t.toLowerCase().replace(/[^a-z\s]/g, ' ').replace(/\s+/g, ' ') + ' '; const squash = t.toLowerCase().replace(/[^a-z]/g, ''); if (/\bf[\W_]*[u*@]?[\W_]*c[\W_]*k|\bsh[\W_]*[i1!*][\W_]*t\b|\bb[\W_]*[i1!*][\W_]*tch/i.test(t)) return true; return BAD_WORDS.some((w) => x.includes(' ' + w + ' ') || (w.length >= 5 && squash.includes(w.replace(/ /g, '')))); };

var form = document.getElementById('qw-form');
if (!form) return;
var kind = form.dataset.kind, isAsk = kind === 'ask';
function fileName(id) { var i = document.getElementById(id); return i && i.files && i.files[0] ? i.files[0].name : ''; }
var panels = Array.prototype.slice.call(form.querySelectorAll('.qw-panel'));
var bars = Array.prototype.slice.call(document.querySelectorAll('.qw-bar span'));
var stepNo = document.getElementById('qw-stepno'), stepTitle = document.getElementById('qw-title'), stepSub = document.getElementById('qw-sub');
var back = document.getElementById('qw-back'), next = document.getElementById('qw-next'), send = document.getElementById('qw-send'), loose = document.getElementById('qw-loose');
var TT = isAsk
  ? [['Pick a topic', 'Which area is your question about? Not sure is fine.'], ['Write your question', 'Use simple words. One concern per question.'], ['Check and send', 'Make sure everything is right.']]
  : [['Who and where', 'Tell us who your complaint is about and where it happened.'], ['Tell us what happened', 'Write it in order and add your proof.'], ['Check and send', 'Make sure everything is right.']];
var step = 0;

function $(id) { return document.getElementById(id); }
function val(id) { var e = $(id); return e ? e.value.trim() : ''; }
function clearErrors() { form.querySelectorAll('.qw-err').forEach(function (e) { e.textContent = ''; }); loose.textContent = ''; }
function fail(id, msg) { var e = form.querySelector('.qw-err[data-for="' + id + '"]'); if (e) e.textContent = msg; else loose.textContent = msg; }

function show(n) {
  step = n;
  panels.forEach(function (p, i) { p.hidden = i !== n; });
  bars.forEach(function (b, i) { b.className = i <= n ? 'on' : ''; });
  stepNo.textContent = 'Step ' + (n + 1) + ' of 3';
  stepTitle.textContent = TT[n][0]; stepSub.textContent = TT[n][1];
  back.hidden = n === 0; next.hidden = n === 2; send.hidden = n !== 2;
  if (n === 2) fillReview();
}

function chosenArea() { var r = form.querySelector('input[name="practice_area"]:checked'); if (r) return r.value; var s = $('id_practice_area_sel'); return s ? s.value : ''; }

function fillReview() {
  var rows = isAsk
    ? [['Type', 'Legal question'], ['Practice area', chosenArea()], ['Question', val('id_title')], ['Details', val('id_details')]]
    : [['Type', 'Complaint'], ['Practice area', chosenArea()], ['Against', val('id_against')], ['When / where', val('id_incident_date') + ' · ' + val('id_incident_place')], ['What happened', val('id_details')], ['Valid ID', fileName('id_valid_id') || 'Not added'], ['Proof', fileName('id_evidence') || 'None']];
  var box = $('qw-review'); box.textContent = '';
  rows.forEach(function (r) {
    var row = document.createElement('div'); row.className = 'qw-row';
    var k = document.createElement('span'); k.className = 'qw-k'; k.textContent = r[0];
    var v = document.createElement('span'); v.className = 'qw-v'; v.textContent = r[1];
    row.appendChild(k); row.appendChild(v); box.appendChild(row);
  });
}

// Same checks, same wording, same order as the prototype's qNext
function stepOk() {
  clearErrors();
  var rude = isRude(val('id_title') + ' ' + val('id_details'));
  if (isAsk) {
    if (step !== 1) return true;
    var t = val('id_title'), d = val('id_details');
    if (!t) { fail('id_title', 'Please write your question.'); return false; }
    if (isGibberish(t, 2)) { fail('id_title', rude ? 'Please keep it respectful. Your request was not sent.' : 'Your question does not look like real words. Please write it in a short sentence.'); return false; }
    if (!d) { fail('id_details', 'Please add some details.'); return false; }
    if (rude) { fail('id_details', 'Please keep it respectful. Your request was not sent.'); return false; }
    if (isGibberish(d, 4)) { fail('id_details', 'Your details do not look like real words. Please describe what happened in at least a few words.'); return false; }
    return true;
  }
  if (step === 0) {
    if (!val('id_against')) { fail('id_against', 'Please fill in who it is against.'); return false; }
    if (!val('id_incident_place')) { fail('id_incident_place', 'Please fill in where it happened.'); return false; }
    return true;
  }
  if (step === 1) {
    var dd = val('id_details');
    if (!dd) { fail('id_details', 'Please describe what happened.'); return false; }
    if (rude) { fail('id_details', 'Please keep it respectful. Your request was not sent.'); return false; }
    if (isGibberish(dd, 4)) { fail('id_details', 'Your details do not look like real words. Please describe what happened in at least a few words.'); return false; }
    if (!$('id_valid_id').files.length) { fail('id_valid_id', 'Please upload your valid ID.'); return false; }
  }
  return true;
}

next.addEventListener('click', function () { if (stepOk()) show(Math.min(step + 1, 2)); });
back.addEventListener('click', function () { clearErrors(); show(Math.max(step - 1, 0)); });
form.addEventListener('submit', function (e) {
  if (step !== 2) { e.preventDefault(); if (stepOk()) show(step + 1); return; }
  if (!($('id_agree_privacy').checked && $('id_agree_terms').checked)) { e.preventDefault(); fail('qw-ticks', 'Please tick both boxes to send.'); }
});
// Real file pickers: show the chosen file name on the button and tick it
form.querySelectorAll('[data-file]').forEach(function (box) {
  var input = box.querySelector('input[type=file]'), label = box.querySelector('span'), idle = label.textContent;
  input.addEventListener('change', function () {
    var f = input.files[0], err = form.querySelector('.qw-err[data-for="' + box.dataset.file + '"]');
    if (f && f.size > 5 * 1024 * 1024) { input.value = ''; f = null; if (err) err.textContent = 'That file is too big. The limit is 5 MB.'; }
    else if (err) err.textContent = '';
    box.classList.toggle('on', !!f);
    label.textContent = f ? f.name : idle;
  });
});

// If the server sent errors back, open the step that holds the first one
var firstErr = form.querySelector('.qw-server-err');
if (firstErr) { var p = firstErr.closest('.qw-panel'); show(panels.indexOf(p)); } else { show(0); }
})();
