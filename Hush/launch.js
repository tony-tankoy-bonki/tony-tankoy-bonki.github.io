// From launch day (9 January 2027, Irish time) pre-order wording becomes download
// wording: each element with data-launch gets that text.
(function () {
  var today = new Intl.DateTimeFormat('en-CA', { timeZone: 'Europe/Dublin' }).format(new Date());
  if (today >= '2027-01-09') {
    document.querySelectorAll('[data-launch]').forEach(function (e) { e.textContent = e.getAttribute('data-launch'); });
  }
})();
