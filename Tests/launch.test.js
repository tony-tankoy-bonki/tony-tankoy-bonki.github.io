// Run with node --test Tests/launch.test.js
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../Hush/launch.js'), 'utf8');
const launch = Date.parse('2027-01-09T00:00:00Z');

function load(t, now) {
  t.mock.timers.enable({ apis: ['Date', 'setTimeout'], now });
  const window = new EventTarget();
  const document = new EventTarget();
  const button = { textContent: 'Pre-order', getAttribute: () => 'Get' };
  document.querySelectorAll = selector => selector === '[data-launch]' ? [button] : [];
  vm.runInNewContext(source, { window, document, Date, setTimeout, clearTimeout });
  return { window, button };
}

test('an open tab changes at midnight in Dublin, never before', t => {
  const { button } = load(t, launch - 1000);
  t.mock.timers.tick(999);
  assert.equal(button.textContent, 'Pre-order');
  t.mock.timers.tick(1);
  assert.equal(button.textContent, 'Get');
});

test('a restored page catches up even if its timer was suspended', t => {
  const { window, button } = load(t, launch - 1000);
  t.mock.timers.setTime(launch + 5000);
  window.dispatchEvent(new Event('pageshow'));
  assert.equal(button.textContent, 'Get');
});

test('a fresh visit on launch day shows download wording immediately', t => {
  assert.equal(load(t, launch).button.textContent, 'Get');
});
