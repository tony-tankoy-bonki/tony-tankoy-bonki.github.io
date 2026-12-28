// Midnight in Dublin on 9 January 2027 is 00:00 UTC.
(function () {
  var launch = Date.parse('2027-01-09T00:00:00Z');
  var timer;

  function update() {
    clearTimeout(timer);
    var remaining = launch - Date.now();
    if (remaining > 0) {
      // Browser timers can wait at most about 25 days at a time.
      timer = setTimeout(update, Math.min(remaining, 2147483647));
      return;
    }
    window.removeEventListener('pageshow', update);
    document.removeEventListener('visibilitychange', update);
    document.querySelectorAll('[data-launch]').forEach(function (e) { e.textContent = e.getAttribute('data-launch'); });
  }

  // A background tab or a page restored from history may have missed its timer.
  window.addEventListener('pageshow', update);
  document.addEventListener('visibilitychange', update);
  update();
})();
