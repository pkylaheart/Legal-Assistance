(function () {
  'use strict';

  var mapArt = document.getElementById('contact-map-art');
  var zoomIn = document.getElementById('contact-map-zoom-in');
  var zoomOut = document.getElementById('contact-map-zoom-out');
  var zoom = 1;

  function renderZoom() {
    if (mapArt) mapArt.style.transform = 'scale(' + zoom + ')';
    if (zoomIn) zoomIn.disabled = zoom >= 3;
    if (zoomOut) zoomOut.disabled = zoom <= 1;
  }

  if (zoomIn) zoomIn.addEventListener('click', function () {
    zoom = Math.min(3, zoom + 0.5);
    renderZoom();
  });
  if (zoomOut) zoomOut.addEventListener('click', function () {
    zoom = Math.max(1, zoom - 0.5);
    renderZoom();
  });
  renderZoom();

  var done = document.getElementById('contact-success-done');
  var dialog = document.getElementById('contact-success');
  if (dialog) {
    dialog.focus();
    if (done) done.addEventListener('click', function () {
      dialog.hidden = true;
      // The prototype takes the user to the support chat after dismissing the confirmation.
      var fab = document.getElementById('chat-fab');
      if (fab) fab.click();
      var ask = document.getElementById('cp-ask');
      if (ask) ask.click();
    });
  }
})();
