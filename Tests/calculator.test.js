const { test } = require('node:test');
const assert = require('node:assert/strict');
const { compare, duration } = require('../Hush/guides/instagram-screen-time-calculator/calculator.js');

test('compare daily targets over 7, 28 and 365 days', () => {
  assert.deepEqual(compare(45, 25), { week: 140, month: 560, year: 7300 });
  assert.equal(duration(7300), '121 h 40 min');
  assert.equal(duration(60), '1 h');
  assert.equal(duration(5), '5 min');
  assert.equal(duration(0), '0 min');
});

test('accept equal minutes and a zero target without overstating savings', () => {
  assert.equal(compare(0, 0).week, 0);
  assert.equal(compare(45, 45).month, 0);
  assert.equal(compare(1440, 0).year, 525600);
});

test('reject invalid minutes and goals above current usage', () => {
  for (const value of [NaN, Infinity, -1, 0.1, 1441, null, '']) {
    assert.equal(compare(value, 0), null);
    assert.equal(compare(60, value), null);
  }
  assert.equal(compare(30, 31), null);
});
