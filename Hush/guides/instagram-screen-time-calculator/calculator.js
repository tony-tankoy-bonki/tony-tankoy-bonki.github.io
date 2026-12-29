(function () {
  function compare(current, goal) {
    const valid = n => Number.isInteger(n) && n >= 0 && n <= 1440;
    if (!valid(current) || !valid(goal) || goal > current) return null;
    const change = current - goal;
    return { week: change * 7, month: change * 28, year: change * 365 };
  }

  function duration(minutes) {
    const hours = Math.floor(minutes / 60);
    const rest = minutes % 60;
    if (!hours) return rest + ' min';
    return hours + ' h' + (rest ? ' ' + rest + ' min' : '');
  }

  if (typeof module !== 'undefined') {
    module.exports = { compare, duration };
    return;
  }

  const byId = id => document.getElementById(id);
  const panel = document.querySelector('.calculator');
  function update() {
    const current = byId('current').valueAsNumber;
    const goal = byId('goal').valueAsNumber;
    const totals = compare(current, goal);
    byId('result').hidden = !totals;
    byId('error').hidden = !!totals;
    if (!totals) {
      byId('error').textContent = compare(current, 0) && compare(goal, 0)
        ? 'Set a goal at or below your current daily minutes.'
        : 'Enter a whole number from 0 to 1,440 in both boxes.';
      return;
    }
    byId('difference').textContent = goal === current
      ? 'No change in daily time'
      : duration(current - goal) + ' less each day';
    byId('kept').style.width = (current ? goal / current * 100 : 100) + '%';
    byId('split').textContent = duration(goal) + ' for Instagram out of ' + duration(current) + ' now';
    for (const key of Object.keys(totals)) byId(key).textContent = duration(totals[key]);
  }

  panel.addEventListener('input', update);
  window.addEventListener('pageshow', update);
  update();
  panel.hidden = false;
})();
