import assert from 'node:assert/strict';
import test from 'node:test';
import {chartDomain} from '../src/mymoney/static/charts.mjs';

test('bars include both positive and negative values and the zero baseline', () => {
  assert.deepEqual(chartDomain([{income: 300, expense: -100}], ['income', 'expense'], true), {min: -100, max: 300});
  assert.deepEqual(chartDomain([{income: 300}], ['income'], true), {min: 0, max: 300});
});

test('missing snapshots stay missing and a single snapshot has a finite scale', () => {
  assert.equal(chartDomain([{assets: null}], ['assets']), null);
  assert.deepEqual(chartDomain([{assets: null}, {assets: 100}], ['assets']), {min: 90, max: 110});
  assert.equal(chartDomain([], ['assets']), null);
});
