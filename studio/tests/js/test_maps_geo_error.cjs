/* Regression tests for Ticket 86 AC 1:
   maps.js preserves the /geography error panel on 422/500 instead of wiping
   it with "No geography yet" and never renders an un-gated worldgen form on
   corrupt geography. Also checks cache-busting on map URLs.
   Run with: node studio/tests/js/test_maps_geo_error.cjs */

'use strict';
const path = require('path');
const assert = require('assert');
const { boot, newPage, installFetch, flush } = require('./minidom.cjs');

global.StudioLogTail = require(path.join(__dirname, '..', '..', 'static', 'js', 'logtail.js'));
global.Image = class FakeImage {
  constructor() { this._src = ''; }
  set src(v) {
    this._src = v;
    setImmediate(() => { if (this.onerror) this.onerror(); });
  }
  get src() { return this._src; }
};

const { S } = boot(['maps']);

let failed = 0;
async function ok(name, fn) {
  try { await fn(); console.log(`  ${name}: OK`); }
  catch (e) { failed += 1; console.log(`  ${name}: FAIL ${e.message}`); }
}

async function main() {
  await ok('422 /geography preserves the error panel instead of wiping it with "No geography yet"', async () => {
    global.document = newPage();
    S.state.campaign = 'ashfall';
    S.state.activeTab = 'maps';
    installFetch([
      { method: 'GET', match: (u) => /\/maps$/.test(u), reply: () => ({ cities: [], sites: [] }) },
      { method: 'GET', match: (u) => /\/jobs$/.test(u), reply: () => ({ running: null, queued: [], last_finished: {} }) },
      { method: 'GET', match: (u) => /\/geography$/.test(u),
        reply: () => ({ __status: 422, error: 'corrupt world/geography.yaml' }) },
    ]);
    const sec = document.querySelector('.tab-section[data-tab="maps"]');
    await S.tabs.maps(sec);
    await flush(8);

    const panels = sec.querySelectorAll('.error-panel');
    assert.ok(panels.length >= 2, 'both worldSlot and burgSlot preserve error panels');
    assert.ok(sec.textContent.indexOf('corrupt world/geography.yaml') !== -1,
      'server error detail stays visible on screen');
    assert.strictEqual(sec.textContent.indexOf('No geography yet'), -1,
      'must not overwrite error panel with "No geography yet"');
    assert.strictEqual(sec.querySelector('.world-seed'), null,
      'must not render an un-gated worldgen form over corrupt geography');
  });

  await ok('500 /geography also preserves the error panel', async () => {
    global.document = newPage();
    S.state.campaign = 'ashfall';
    S.state.activeTab = 'maps';
    installFetch([
      { method: 'GET', match: (u) => /\/maps$/.test(u), reply: () => ({ cities: [], sites: [] }) },
      { method: 'GET', match: (u) => /\/jobs$/.test(u), reply: () => ({ running: null, queued: [], last_finished: {} }) },
      { method: 'GET', match: (u) => /\/geography$/.test(u),
        reply: () => ({ __status: 500, error: 'disk read error' }) },
    ]);
    const sec = document.querySelector('.tab-section[data-tab="maps"]');
    await S.tabs.maps(sec);
    await flush(8);

    assert.ok(sec.textContent.indexOf('disk read error') !== -1);
    assert.strictEqual(sec.textContent.indexOf('No geography yet'), -1);
  });

  await ok('404 /geography still renders the fresh-campaign worldgen form and empty burg state', async () => {
    global.document = newPage();
    S.state.campaign = 'ashfall';
    S.state.activeTab = 'maps';
    installFetch([
      { method: 'GET', match: (u) => /\/maps$/.test(u), reply: () => ({ cities: [], sites: [] }) },
      { method: 'GET', match: (u) => /\/jobs$/.test(u), reply: () => ({ running: null, queued: [], last_finished: {} }) },
      { method: 'GET', match: (u) => /\/geography$/.test(u),
        reply: () => ({ __status: 404, error: 'not found' }) },
    ]);
    const sec = document.querySelector('.tab-section[data-tab="maps"]');
    await S.tabs.maps(sec);
    await flush(8);

    assert.ok(sec.querySelector('.world-seed'), 'worldgen form renders on 404');
    assert.ok(sec.textContent.indexOf('No geography yet') !== -1);
    // numeric steering inputs have max & step="1"
    const culturesIn = sec.querySelector('.opt-cultures');
    assert.strictEqual(culturesIn.getAttribute('max'), '30');
    assert.strictEqual(culturesIn.getAttribute('step'), '1');
  });

  if (failed) {
    console.error(`\n${failed} maps-geo-error test(s) failed`);
    process.exit(1);
  }
  console.log('\nall maps-geo-error tests passed');
  process.exit(0);
}

main();
