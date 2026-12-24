/* Regression tests for Ticket 85 AC 1:
   Cancelling a queued job (design, backstory, missingPages, goals, forecast,
   week, maps) must never resolve runJob() as null into callers' success paths:
   never calls applyDesign(), never wipes typed faction rows, never renders a
   green success banner/toast, and never writes a false failure error.
   Run with: node studio/tests/js/test_job_cancel_honesty.cjs */

'use strict';
const path = require('path');
const assert = require('assert');
const { boot, newPage, installFetch, flush } = require('./minidom.cjs');

global.StudioLogTail = require(path.join(__dirname, '..', '..', 'static', 'js', 'logtail.js'));

// maps.js creates new Image() for world/map.svg — fail it immediately so
// Render world map panel appears when geography exists.
global.Image = class FakeImage {
  constructor() { this._src = ''; }
  set src(v) {
    this._src = v;
    setImmediate(() => { if (this.onerror) this.onerror(); });
  }
  get src() { return this._src; }
};

const { S } = boot(['sim', 'world', 'maps']);

function confirmModal() {
  const btn = document.querySelector('.modal-overlay [data-act="confirm"]');
  assert.ok(btn, 'confirmRun modal should be open');
  btn.closest('.modal-overlay').fire('click', { target: btn });
}

function toastsOfKind(kind) {
  return Array.from(document.querySelectorAll('#toasts .toast-' + kind))
    .map((el) => el.textContent);
}

let failed = 0;
async function ok(name, fn) {
  try { await fn(); console.log(`  ${name}: OK`); }
  catch (e) { failed += 1; console.log(`  ${name}: FAIL ${e.message}`); }
}

const CANCELLED_JOB = {
  id: 'j-cancel', status: 'cancelled', error: 'Cancelled while queued.',
  log: [], result: null
};

async function main() {
  await ok('cancelling a queued design job preserves typed faction rows and never shows green success', async () => {
    global.document = newPage();
    S.state.campaign = 'ashfall';
    S.state.activeTab = 'sim';
    installFetch([
      { method: 'GET', match: (u) => /\/simulation$/.test(u),
        reply: () => ({ __status: 404, error: 'no sim' }) },
      { method: 'GET', match: (u) => /\/jobs$/.test(u),
        reply: () => ({ running: null, queued: [], last_finished: {} }) },
      { method: 'POST', match: (u) => /\/simulation\/design$/.test(u),
        reply: () => ({ job_id: 'j-cancel', queued: true, queue_position: 1 }) },
      { method: 'GET', match: (u) => /\/api\/jobs\/j-cancel\?campaign=ashfall$/.test(u),
        reply: () => CANCELLED_JOB },
    ]);
    const sec = document.querySelector('.tab-section[data-tab="sim"]');
    await S.tabs.sim(sec);
    await flush();

    // DM types their own faction names manually
    const rows = sec.querySelectorAll('.sand-faction');
    assert.strictEqual(rows.length, 2, 'two initial faction rows exist');
    rows[0].querySelector('.f-name').value = 'Iron Wardens';
    rows[1].querySelector('.f-name').value = 'Silt Guild';
    sec.querySelector('.design-premise').value = 'A river toll war';

    sec.querySelector('.design-run').click();
    await flush(3);
    confirmModal();
    await flush(12);

    const afterRows = sec.querySelectorAll('.sand-faction');
    assert.strictEqual(afterRows.length, 2, 'typed faction rows were not wiped');
    assert.strictEqual(afterRows[0].querySelector('.f-name').value, 'Iron Wardens');
    assert.strictEqual(afterRows[1].querySelector('.f-name').value, 'Silt Guild');
    assert.strictEqual(toastsOfKind('ok').length, 0,
      'no green success toast on cancel: ' + JSON.stringify(toastsOfKind('ok')));
    assert.ok(toastsOfKind('info').some((t) => /cancelled/i.test(t)),
      'info toast announces cancellation');
    assert.strictEqual(sec.querySelector('.design-run').disabled, false);
    assert.strictEqual(sec.querySelector('.design-regenerate').disabled, false);
  });

  await ok('cancelling a queued backstory job shows no green success panel and no false failure error', async () => {
    global.document = newPage();
    S.state.campaign = 'ashfall';
    S.state.activeTab = 'world';
    installFetch([
      { method: 'GET', match: (u) => /\/lore\/summary$/.test(u),
        reply: () => ({ entries: 0, pages: 0, pending: 0 }) },
      { method: 'GET', match: (u) => /\/links$/.test(u),
        reply: () => ({ dangling: [] }) },
      { method: 'GET', match: (u) => /\/lore\/path$/.test(u),
        reply: () => ({ path: '/tmp/camp' }) },
      { method: 'GET', match: (u) => /\/jobs$/.test(u),
        reply: () => ({ running: null, queued: [], last_finished: {} }) },
      { method: 'GET', match: (u) => /\/campaign\/ashfall$/.test(u),
        reply: () => ({ name: 'ashfall', git: true }) },
      { method: 'POST', match: (u) => /\/lore\/entries$/.test(u),
        reply: () => ({ job_id: 'j-cancel', queued: true }) },
      { method: 'GET', match: (u) => /\/api\/jobs\/j-cancel\?campaign=ashfall$/.test(u),
        reply: () => CANCELLED_JOB },
    ]);
    const sec = document.querySelector('.tab-section[data-tab="world"]');
    await S.tabs.world(sec);
    await flush();

    const form = sec.querySelector('.focus-input').closest('form');
    const card = form.closest('.panel');
    form.fire('submit');
    await flush(3);
    confirmModal();
    await flush(12);

    assert.strictEqual(card.querySelectorAll('.success-panel').length, 0,
      'cancelled backstory must not render a green .success-panel');
    assert.strictEqual(toastsOfKind('ok').length, 0,
      'no green toast on cancelled backstory');
    assert.ok(toastsOfKind('info').some((t) => /cancelled/i.test(t)),
      'info toast announces cancellation');
    assert.strictEqual(card.querySelectorAll('.form-error .error-panel').length, 0,
      'cancelled backstory must not record a false error panel');
    assert.strictEqual(card.querySelectorAll('.section-error-slot .error-panel').length, 0,
      'cancelled backstory must not render a false section error');
  });

  await ok('cancelling a queued missingPages job shows no green success panel and no false failure error', async () => {
    global.document = newPage();
    S.state.campaign = 'ashfall';
    S.state.activeTab = 'world';
    installFetch([
      { method: 'GET', match: (u) => /\/lore\/summary$/.test(u),
        reply: () => ({ entries: 1, pages: 1, pending: 0 }) },
      { method: 'GET', match: (u) => /\/lore\/pages\/missing$/.test(u),
        reply: () => ({ targets: [{ target: 'Old Keep', sources: ['a.md'] }] }) },
      { method: 'GET', match: (u) => /\/lore\/path$/.test(u),
        reply: () => ({ path: '/tmp/camp' }) },
      { method: 'GET', match: (u) => /\/jobs$/.test(u),
        reply: () => ({ running: null, queued: [], last_finished: {} }) },
      { method: 'GET', match: (u) => /\/campaign\/ashfall$/.test(u),
        reply: () => ({ name: 'ashfall', git: true }) },
      { method: 'POST', match: (u) => /\/lore\/pages\/missing$/.test(u),
        reply: () => ({ job_id: 'j-cancel', queued: true }) },
      { method: 'GET', match: (u) => /\/api\/jobs\/j-cancel\?campaign=ashfall$/.test(u),
        reply: () => CANCELLED_JOB },
    ]);
    const sec = document.querySelector('.tab-section[data-tab="world"]');
    await S.tabs.world(sec);
    await flush();

    const btn = sec.querySelector('.missing-write');
    assert.ok(btn && !btn.disabled, 'missing-pages button enabled');
    const card = btn.closest('.panel');
    btn.click();
    await flush(3);
    confirmModal();
    await flush(12);

    assert.strictEqual(card.querySelectorAll('.success-panel').length, 0,
      'cancelled missingPages must not render a green .success-panel');
    assert.strictEqual(toastsOfKind('ok').length, 0);
    assert.ok(toastsOfKind('info').some((t) => /cancelled/i.test(t)),
      'info toast announces cancellation');
    assert.strictEqual(card.querySelectorAll('.form-error .error-panel').length, 0,
      'cancelled missingPages must not render a false error panel');
    assert.strictEqual(card.querySelectorAll('.section-error-slot .error-panel').length, 0,
      'cancelled missingPages must not render a false section error');
  });

  await ok('cancelling queued goals, forecast, and week jobs never shows green success or re-renders', async () => {
    global.document = newPage();
    S.state.campaign = 'ashfall';
    S.state.activeTab = 'sim';
    let simFetches = 0;
    installFetch([
      { method: 'GET', match: (u) => /\/simulation$/.test(u),
        reply: () => {
          simFetches += 1;
          return {
            clock: { week: 1, season: 'spring' },
            factions: [{ id: 'f1', name: 'Guild', kind: 'guild', resources: {} }],
            rumors: [], events: [], chronicles: [], places: [], projects: []
          };
        } },
      { method: 'GET', match: (u) => /\/simulation\/projects$/.test(u),
        reply: () => ({ projects: [] }) },
      { method: 'GET', match: (u) => /\/campaign\/ashfall$/.test(u),
        reply: () => ({ name: 'ashfall', git: true }) },
      { method: 'GET', match: (u) => /\/jobs$/.test(u),
        reply: () => ({ running: null, queued: [], last_finished: {} }) },
      { method: 'POST', match: (u) => /\/simulation\/(goal-review|forecast|week)$/.test(u),
        reply: () => ({ job_id: 'j-cancel', queued: true }) },
      { method: 'GET', match: (u) => /\/api\/jobs\/j-cancel\?campaign=ashfall$/.test(u),
        reply: () => CANCELLED_JOB },
    ]);
    const sec = document.querySelector('.tab-section[data-tab="sim"]');
    await S.tabs.sim(sec);
    await flush();
    const initialFetches = simFetches;

    for (const sel of ['.goal-review-btn', '.forecast-run-btn', '.run-week-btn']) {
      sec.querySelector(sel).click();
      await flush(3);
      confirmModal();
      await flush(12);
    }

    assert.strictEqual(sec.querySelectorAll('.success-panel').length, 0,
      'cancelled goals/forecast/week must not show green .success-panel');
    assert.strictEqual(toastsOfKind('ok').length, 0,
      'cancelled goals/forecast/week must not show green ok toasts');
    assert.strictEqual(simFetches, initialFetches,
      'cancelled jobs must not trigger a sim tab re-render');
  });

  await ok('cancelling queued world and world-map jobs never toasts ok or jumps tabs', async () => {
    global.document = newPage();
    S.state.campaign = 'ashfall';
    S.state.activeTab = 'maps';
    let mapFetches = 0;
    installFetch([
      { method: 'GET', match: (u) => /\/maps$/.test(u),
        reply: () => { mapFetches += 1; return { cities: [], sites: [] }; } },
      { method: 'GET', match: (u) => /\/jobs$/.test(u),
        reply: () => ({ running: null, queued: [], last_finished: {} }) },
      { method: 'GET', match: (u) => /\/geography$/.test(u),
        reply: () => ({ seed: 'seed1', burgs: [] }) },
      { method: 'POST', match: (u) => /\/(world|maps\/world-map)$/.test(u),
        reply: () => ({ job_id: 'j-cancel', queued: true }) },
      { method: 'GET', match: (u) => /\/api\/jobs\/j-cancel\?campaign=ashfall$/.test(u),
        reply: () => CANCELLED_JOB },
    ]);
    const sec = document.querySelector('.tab-section[data-tab="maps"]');
    await S.tabs.maps(sec);
    await flush(10);
    const initialFetches = mapFetches;

    // 1. Cancel world-map render
    const renderBtn = sec.querySelector('.render-map-btn');
    assert.ok(renderBtn, 'Render world map button shown when map.svg fails');
    renderBtn.click();
    await flush(12);
    assert.strictEqual(toastsOfKind('ok').length, 0,
      'cancelled render-world-map must not toast "World map rendered"');
    assert.strictEqual(mapFetches, initialFetches,
      'cancelled render-world-map must not re-render maps tab');

    // 2. Cancel world regeneration
    const forceChk = sec.querySelector('.force-toggle');
    if (forceChk) {
      forceChk.checked = true;
      forceChk.fire('change');
    }
    const seedIn = sec.querySelector('.world-seed');
    seedIn.value = 'new-seed';
    const worldForm = seedIn.closest('form');
    const worldBtn = worldForm.querySelector('button[type="submit"]');
    worldForm.fire('submit');
    await flush(12);
    assert.strictEqual(toastsOfKind('ok').length, 0,
      'cancelled world generation must not toast ok');
    assert.strictEqual(worldBtn.disabled, false,
      'cancelled world generation re-enables submit when force is checked');
    assert.strictEqual(mapFetches, initialFetches,
      'cancelled world generation must not re-render maps tab');
  });

  if (failed) {
    console.error(`\n${failed} job-cancel-honesty test(s) failed`);
    process.exit(1);
  }
  console.log('\nall job-cancel-honesty tests passed');
}

main();
