/* Regression tests for Ticket 86 AC 3:
   sim.js renders a working Discard button when GET /simulation/proposal or
   GET /simulation/forecast returns 422 for a damaged bundle so the campaign
   is never deadlocked.
   Run with: node studio/tests/js/test_damaged_bundle_discard.cjs */

'use strict';
const path = require('path');
const assert = require('assert');
const { boot, newPage, installFetch, flush } = require('./minidom.cjs');

global.StudioLogTail = require(path.join(__dirname, '..', '..', 'static', 'js', 'logtail.js'));

const { S } = boot(['sim']);

function confirmModal() {
  const btn = document.querySelector('.modal-overlay [data-act="confirm"]');
  assert.ok(btn, 'confirmRun modal should be open');
  btn.closest('.modal-overlay').fire('click', { target: btn });
}

let failed = 0;
async function ok(name, fn) {
  try { await fn(); console.log(`  ${name}: OK`); }
  catch (e) { failed += 1; console.log(`  ${name}: FAIL ${e.message}`); }
}

async function main() {
  await ok('422 on /simulation/proposal renders a working Discard damaged proposal button', async () => {
    global.document = newPage();
    S.state.campaign = 'ashfall';
    S.state.activeTab = 'sim';
    let discarded = false;
    const log = installFetch([
      { method: 'GET', match: (u) => /\/simulation$/.test(u),
        reply: () => ({
          clock: { week: 2, season: 'spring' },
          factions: [{ id: 'f1', name: 'Guild', kind: 'guild', resources: {} }],
          pending_proposal: discarded ? null : 'prop-broken-1',
          rumors: [], events: [], chronicles: [], places: [], projects: []
        }) },
      { method: 'GET', match: (u) => /\/simulation\/proposal$/.test(u),
        reply: () => ({ __status: 422, error: 'proposal bundle is damaged: invalid YAML' }) },
      { method: 'POST', match: (u) => /\/simulation\/proposal\/prop-broken-1\/discard$/.test(u),
        reply: () => { discarded = true; return { ok: true }; } },
      { method: 'GET', match: (u) => /\/simulation\/projects$/.test(u),
        reply: () => ({ projects: [] }) },
      { method: 'GET', match: (u) => /\/campaign\/ashfall$/.test(u),
        reply: () => ({ name: 'ashfall', git: true }) },
      { method: 'GET', match: (u) => /\/jobs$/.test(u),
        reply: () => ({ running: null, queued: [], last_finished: {} }) },
    ]);

    const sec = document.querySelector('.tab-section[data-tab="sim"]');
    await S.tabs.sim(sec);
    await flush(6);

    const discardBtn = sec.querySelector('.proposal-panel .prop-discard');
    assert.ok(discardBtn, 'Discard damaged proposal button rendered on 422');
    assert.ok(sec.querySelector('.proposal-panel .error-panel'), 'error panel still shown');

    discardBtn.click();
    await flush(3);
    confirmModal();
    await flush(8);

    assert.strictEqual(discarded, true, 'POST .../proposal/prop-broken-1/discard fired');
    assert.ok(log.some((e) => e.method === 'POST' && /\/prop-broken-1\/discard$/.test(e.url)));
  });

  await ok('422 on /simulation/forecast renders a working Discard damaged forecast button', async () => {
    global.document = newPage();
    S.state.campaign = 'ashfall';
    S.state.activeTab = 'sim';
    let discarded = false;
    const log = installFetch([
      { method: 'GET', match: (u) => /\/simulation$/.test(u),
        reply: () => ({
          clock: { week: 2, season: 'spring' },
          factions: [{ id: 'f1', name: 'Guild', kind: 'guild', resources: {} }],
          active_forecast: discarded ? null : 'fc-broken-9',
          rumors: [], events: [], chronicles: [], places: [], projects: []
        }) },
      { method: 'GET', match: (u) => /\/simulation\/forecast$/.test(u),
        reply: () => ({ __status: 422, error: 'forecast bundle is damaged' }) },
      { method: 'POST', match: (u) => /\/simulation\/forecast\/fc-broken-9\/discard$/.test(u),
        reply: () => { discarded = true; return { ok: true }; } },
      { method: 'GET', match: (u) => /\/simulation\/projects$/.test(u),
        reply: () => ({ projects: [] }) },
      { method: 'GET', match: (u) => /\/campaign\/ashfall$/.test(u),
        reply: () => ({ name: 'ashfall', git: true }) },
      { method: 'GET', match: (u) => /\/jobs$/.test(u),
        reply: () => ({ running: null, queued: [], last_finished: {} }) },
    ]);

    const sec = document.querySelector('.tab-section[data-tab="sim"]');
    await S.tabs.sim(sec);
    await flush(6);

    const discardBtn = sec.querySelector('.forecast-panel .forecast-discard');
    assert.ok(discardBtn, 'Discard damaged forecast button rendered on 422');
    discardBtn.click();
    await flush(3);
    confirmModal();
    await flush(8);

    assert.strictEqual(discarded, true, 'POST .../forecast/fc-broken-9/discard fired');
    assert.ok(log.some((e) => e.method === 'POST' && /\/fc-broken-9\/discard$/.test(e.url)));
  });

  if (failed) {
    console.error(`\n${failed} damaged-bundle-discard test(s) failed`);
    process.exit(1);
  }
  console.log('\nall damaged-bundle-discard tests passed');
  process.exit(0);
}

main();
