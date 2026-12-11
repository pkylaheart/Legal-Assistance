/* Floating support chat.
   The "AI helper" answers questions about USING the website (from the FAQ table).
   Legal questions are never answered here: the person is sent to a real staff member.
   All text is added with textContent, so nothing typed can run as HTML (XSS safe). */
(function () {
  var script = document.currentScript;
  var HANDOFF_URL = script.dataset.handoffUrl, SEND_URL = script.dataset.sendUrl, HISTORY_URL = script.dataset.historyUrl;
  var faqEl = document.getElementById('faq-data');   // only rendered for signed-in people
  var faqs = faqEl ? JSON.parse(faqEl.textContent || '[]') : [];
  var LEGAL = ['salary', 'sahod', 'kaso', 'case', 'harass', 'annul', 'land', 'lupa', 'sue', 'demanda', 'abuse',
               'rights', 'contract', 'debt', 'utang', 'police', 'vawc', 'custody', 'evict', 'fired', 'tanggal',
               'illegal', 'legal advice', 'lawyer', 'scam', 'threat'];

  var fab = document.getElementById('chat-fab'), panel = document.getElementById('chat-panel');

  /* Signed out: the panel only asks the person to create an account / log in (no chat, no AI, no staff).
     Only open and close work here. */
  if (!document.getElementById('cp-thread')) {
    var openGuest = function (o) {
      panel.classList.toggle('open', o); fab.setAttribute('aria-expanded', o);
      document.getElementById('fab-chat').style.display = o ? 'none' : '';
      document.getElementById('fab-x').style.display = o ? '' : 'none';
    };
    fab.addEventListener('click', function () { openGuest(!panel.classList.contains('open')); });
    panel.querySelectorAll('[data-close]').forEach(function (b) { b.addEventListener('click', function () { openGuest(false); }); });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && panel.classList.contains('open')) openGuest(false); });
    return;
  }
  var home = document.getElementById('cp-home'), thread = document.getElementById('cp-thread');
  var list = document.getElementById('cp-msgs'), form = document.getElementById('cp-form'), input = document.getElementById('cp-text');
  var mode = 'ai', started = false;

  function csrf() {
    var el = panel.querySelector('[name=csrfmiddlewaretoken]');
    return el ? el.value : '';
  }
  function post(url, data) {
    var body = new URLSearchParams(data || {});
    return fetch(url, { method: 'POST', body: body, credentials: 'same-origin',
                        headers: { 'X-CSRFToken': csrf() } }).then(function (r) { return r.json(); })
      .then(function (res) { if (res && res.login_required) { window.location.reload(); } return res; });
  }
  function add(who, text) {
    var row = document.createElement('div'); row.className = 'cm ' + who;
    var bubble = document.createElement('div'); bubble.textContent = text;
    row.appendChild(bubble); list.appendChild(row);
  }
  function addFaq() {
    var card = document.createElement('div'); card.className = 'faq-card';
    var t = document.createElement('div'); t.className = 't'; t.textContent = 'Common questions'; card.appendChild(t);
    faqs.forEach(function (f) {
      var b = document.createElement('button'); b.type = 'button'; b.textContent = f.question;
      b.addEventListener('click', function () { add('me', f.question); ask(f.question, function () { add('them', f.answer); }); });
      card.appendChild(b);
    });
    var p = document.createElement('button'); p.type = 'button'; p.className = 'person'; p.textContent = 'Talk to a real person';
    p.addEventListener('click', handoff); card.appendChild(p);
    var row = document.createElement('div'); row.className = 'cm'; row.appendChild(card); list.appendChild(row);
  }
  function later(fn) { setTimeout(fn, 550); }
  function show(view) {
    home.classList.toggle('on', view === 'home'); thread.classList.toggle('on', view === 'chat');
    panel.querySelectorAll('[data-tab]').forEach(function (b) { b.classList.toggle('on', b.dataset.tab === view); });
    if (view === 'chat' && !started) {
      started = true;
      add('them', "Hi! I'm an AI helper for this website. Tap a question below or type your own. For legal advice, a real person from Atty. Shine's office will help you.");
      addFaq();
    }
    if (view === 'chat') { list.scrollTop = list.scrollHeight; input.focus(); }
  }
  function open(o) {
    panel.classList.toggle('open', o); fab.setAttribute('aria-expanded', o);
    document.getElementById('fab-chat').style.display = o ? 'none' : '';
    document.getElementById('fab-x').style.display = o ? '' : 'none';
  }
  function saved() { window.dispatchEvent(new Event('support:saved')); }   // tells the Messages page to refresh
  function staffLook() {
    mode = 'staff';
    document.getElementById('cp-av').textContent = 'LS'; document.getElementById('cp-av').classList.add('staff');
    document.getElementById('cp-title').textContent = 'Legal Assistance Team';
  }
  function handoff() {
    show('chat');
    if (mode === 'staff') return;
    post(HANDOFF_URL).then(function (res) {
      if (!res.ok) { add('sys', res.error || 'Something went wrong. Please try again.'); return; }
      staffLook();
      add('sys', 'Connected to the Legal Assistance Team. A real person will reply during office hours (Mon – Fri, 9 AM – 5 PM).');
      add('staff', "Good day! Please tell us briefly what happened, and we'll guide you on the next step.");
      saved();
    }).catch(function () { add('sys', 'No connection. Please try again.'); });
  }
  /* Every line is saved on the server (so the Messages page shows the same thread).
     The server also answers for the AI helper; if it cannot be reached, the local answer below is used. */
  function ask(text, offline) {
    post(SEND_URL, { text: text }).then(function (res) {
      if (!res.ok) { add('sys', res.error || 'Message not sent.'); return; }
      saved();
      if (res.staff) {
        if (mode !== 'staff') { staffLook(); add('sys', 'You are chatting with the Legal Assistance Team.'); }
        add('sys', 'Sent. Staff usually reply within a few hours on working days.');
      } else {
        later(function () { add('them', res.reply); if (res.faq) addFaq(); });
      }
    }).catch(function () { if (mode === 'staff') add('sys', 'No connection. Message not sent.'); else later(offline); });
  }
  function botReply(text) {
    var q = text.toLowerCase();
    if (LEGAL.some(function (k) { return q.indexOf(k) !== -1; })) {
      add('them', "That sounds like a legal question. I'm an AI helper for using this website, so I can't give legal advice. Tap \"Talk to a real person\" and someone from Atty. Shine's office will help you.");
      addFaq(); return;
    }
    var hit = faqs.find(function (f) {
      return (f.keywords || '').split(',').some(function (k) { k = k.trim().toLowerCase(); return k && q.indexOf(k) !== -1; });
    });
    if (hit) add('them', hit.answer);
    else { add('them', "Sorry, I didn't get that. Here are things I can help with:"); addFaq(); }
  }

  /* Bring back the saved conversation (it lives in the database, so it survives logging out and restarts). */
  function restore() {
    fetch(HISTORY_URL, { credentials: 'same-origin' }).then(function (r) { return r.json(); }).then(function (res) {
      if (!res.messages || !res.messages.length || started) return;
      started = true;
      res.messages.forEach(function (m, i) { add(m.who, m.text); if (i === 0) addFaq(); });
      if (res.handed) staffLook();
    }).catch(function () {});
  }
  restore();

  fab.addEventListener('click', function () { open(!panel.classList.contains('open')); });
  panel.querySelectorAll('[data-close]').forEach(function (b) { b.addEventListener('click', function () { open(false); }); });
  panel.querySelectorAll('[data-tab]').forEach(function (b) { b.addEventListener('click', function () { show(b.dataset.tab); }); });
  document.getElementById('cp-ask').addEventListener('click', function () { show('chat'); });
  document.getElementById('cp-person').addEventListener('click', handoff);
  document.getElementById('cp-back').addEventListener('click', function () { show('home'); });
  form.addEventListener('submit', function (e) {
    e.preventDefault();
    var text = input.value.trim().slice(0, 500);
    if (!text) return;
    input.value = ''; add('me', text);
    ask(text, function () { botReply(text); });
  });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && panel.classList.contains('open')) open(false); });
})();
