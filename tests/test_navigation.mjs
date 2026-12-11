import assert from 'node:assert/strict';
import test from 'node:test';
import {resolvePage, monthRange} from '../src/mymoney/static/navigation.mjs';

test('menu URLs and existing bookmarks resolve to their own screen', () => {
  assert.equal(resolvePage('/'), 'dashboard');
  assert.equal(resolvePage('/ledger'), 'ledger');
  assert.equal(resolvePage('/analysis/'), 'analysis');
  assert.equal(resolvePage('/', '#classifications'), 'classifications');
  assert.equal(resolvePage('/', '#analysis-filter'), 'analysis');
  assert.equal(resolvePage('/', '#overview'), 'dashboard');
  assert.equal(resolvePage('/unknown'), 'dashboard');
});

test('monthly ledger link selects the full month including leap day', () => {
  assert.deepEqual(monthRange('2028-02'), {start: '2028-02-01', end: '2028-02-29'});
  assert.deepEqual(monthRange('2026-12'), {start: '2026-12-01', end: '2026-12-31'});
  assert.equal(monthRange('2026-13'), null);
  assert.equal(monthRange('2026-2'), null);
  assert.equal(monthRange(null), null);
});
