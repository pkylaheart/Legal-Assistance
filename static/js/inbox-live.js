/* Messages page: keeps the conversation list and the open thread up to date without reloading.
   Runs right after the support chat saves a message, and every 5 seconds while the tab is open.
   It never scrolls the page and never touches the text box, so a half-written message is kept. */
(function () {
  var busy = false;

  function refresh() {
    if (busy) return;
    busy = true;
    fetch(location.href, { credentials: 'same-origin' }).then(function (r) { return r.ok ? r.text() : ''; }).then(function (html) {
      busy = false;
      if (!html) return;
      var doc = new DOMParser().parseFromString(html, 'text/html');
      var oldList = document.querySelector('.inbox-scroll'), newList = doc.querySelector('.inbox-scroll');
      if (!oldList) { if (newList) location.reload(); return; }          // the very first conversation just appeared
      if (newList && newList.innerHTML !== oldList.innerHTML) {
        var top = oldList.scrollTop; oldList.innerHTML = newList.innerHTML; oldList.scrollTop = top;
      }
      var oldChat = document.getElementById('chat'), newChat = doc.getElementById('chat');
      if (oldChat && newChat && newChat.innerHTML !== oldChat.innerHTML) {
        var atEnd = oldChat.scrollHeight - oldChat.scrollTop - oldChat.clientHeight < 80;
        oldChat.innerHTML = newChat.innerHTML;
        if (atEnd) oldChat.scrollTop = oldChat.scrollHeight;
      }
    }).catch(function () { busy = false; });
  }

  window.addEventListener('support:saved', function () { refresh(); setTimeout(refresh, 1200); setTimeout(refresh, 3500); });
  setInterval(function () { if (document.visibilityState === 'visible') refresh(); }, 5000);
})();
