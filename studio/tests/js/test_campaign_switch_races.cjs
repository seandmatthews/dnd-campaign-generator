/* Regression tests for Ticket 85 AC 3:
   Switching campaigns mid-fetch never lets Campaign A's error, queue strip,
   rerenderIfCurrent, projectIndex, or gitlessNotice overwrite or suppress
   Campaign B's state; out-of-order chronicle and briefing responses are
   discarded.
   Run with: node studio/tests/js/test_campaign_switch_races.cjs */

'use strict';
const path = require('path');
const assert = require('assert');
const { boot, newPage, installFetch, flush } = require('./minidom.cjs');

global.StudioLogTail = require(path.join(__dirname, '..', '..', 'static', 'js', 'logtail.js'));

const { S } = boot(['sim', 'knowledge']);

function deferred() {
  let resolve, reject;
  const p = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise: p, resolve, reject };
}

let failed = 0;
async function ok(name, fn) {
  try { await fn(); console.log(`  ${name}: OK`); }
  catch (e) { failed += 1; console.log(`  ${name}: FAIL ${e.message}`); }
}

async function main() {
  await ok('showTab render token prevents a slow failing Campaign A render from wiping Campaign B', async () => {
    global.document = newPage();
    const slowA = deferred();
    const origRenderer = S.tabs.maps;
    S.tabs.maps = async (section) => {
      const c = S.state.campaign;
      if (c === 'campA') {
        section.appendChild(S.el('<p class="loading">Loading A</p>'));
        await slowA.promise;
        throw { status: 500, error: 'campA blew up' };
      }
      section.appendChild(S.el('<div class="camp-b-live">Campaign B content</div>'));
    };

    S.state.campaign = 'campA';
    S.showTab('maps');
    await flush(2);

    // Switch to campB before campA finishes
    S.state.campaign = 'campB';
    S.showTab('maps');
    await flush(2);
    const sec = document.querySelector('.tab-section[data-tab="maps"]');
    assert.ok(sec.querySelector('.camp-b-live'), 'Campaign B rendered cleanly');

    // Now campA's slow render rejects late
    slowA.resolve();
    await flush(6);
    assert.ok(sec.querySelector('.camp-b-live'),
      'Campaign A failure must not wipe Campaign B rendered content');
    assert.strictEqual(sec.querySelector('.error-panel'), null,
      'Campaign A error panel must not appear on Campaign B');
    S.tabs.maps = origRenderer;
  });

  await ok('pollQueueStrip drops stale Campaign A response and resetQueueStrip clears immediately', async () => {
    global.document = newPage();
    // Pre-populate a visible .queue-strip as if campA previously showed a running job
    document.body.appendChild(S.el('<div class="queue-strip" role="status">Running campA job</div>'));
    const pollA = deferred();
    global.fetch = async (url) => {
      if (/\/campaign\/campA\/jobs$/.test(url)) {
        await pollA.promise;
        return {
          ok: true, status: 200,
          text: async () => JSON.stringify({
            running: { id: 'jA', kind: 'sim-week', status: 'running' },
            queued: []
          })
        };
      }
      if (/\/campaign\/campB\/jobs$/.test(url)) {
        return {
          ok: true, status: 200,
          text: async () => JSON.stringify({ running: null, queued: [] })
        };
      }
      return { ok: true, status: 200, text: async () => '{}' };
    };

    S.state.campaign = 'campA';
    S.pollQueueStrip();

    // Switch to campB and reset strip
    S.state.campaign = 'campB';
    S.resetQueueStrip();
    assert.strictEqual(document.querySelector('.queue-strip'), null,
      'resetQueueStrip removes .queue-strip immediately');

    S.pollQueueStrip();
    await flush(3);
    // Now campA's slow poll resolves late
    pollA.resolve();
    await flush(4);

    assert.strictEqual(document.querySelector('.queue-strip'), null,
      'stale campA queue poll must not render .queue-strip on campB');
  });

  await ok('rerenderIfCurrent(tab, camp) ignores completions from another campaign', async () => {
    global.document = newPage();
    let renderedFor = [];
    const orig = S.tabs.sim;
    S.tabs.sim = async () => { renderedFor.push(S.state.campaign); };

    S.state.campaign = 'campB';
    S.state.activeTab = 'sim';

    // Campaign A's job finishes while user is viewing Campaign B
    S.rerenderIfCurrent('sim', 'campA');
    await flush(3);
    assert.deepStrictEqual(renderedFor, [],
      'rerenderIfCurrent must not re-render campB when campA finishes');

    // Campaign B's own job finishes while user is viewing Campaign B
    S.rerenderIfCurrent('sim', 'campB');
    await flush(3);
    assert.deepStrictEqual(renderedFor, ['campB'],
      'rerenderIfCurrent still re-renders when tab AND campaign match');

    S.tabs.sim = orig;
  });

  await ok('late snapshotBanner(campA) does not fetch campB or suppress campB gitless notice', async () => {
    global.document = newPage();
    localStorage.removeItem('campaign-studio.gitless-notice.campA');
    localStorage.removeItem('campaign-studio.gitless-notice.campB');

    const snapA = deferred();
    const fetched = [];
    global.fetch = async (url) => {
      fetched.push(url);
      if (/\/campaign\/campA$/.test(url)) {
        await snapA.promise;
        return {
          ok: true, status: 200,
          text: async () => JSON.stringify({
            name: 'campA',
            publication: { transactions: [{ snapshot: { state: 'unavailable', reason: 'no git' } }] }
          })
        };
      }
      if (/\/campaign\/campB$/.test(url)) {
        return {
          ok: true, status: 200,
          text: async () => JSON.stringify({
            name: 'campB',
            publication: { transactions: [{ snapshot: { state: 'unavailable', reason: 'no git' } }] }
          })
        };
      }
      return { ok: true, status: 200, text: async () => '{}' };
    };

    S.state.campaign = 'campA';
    const pBannerA = S.snapshotBanner('campA');

    // Switch to campB before campA's fetch settles
    S.state.campaign = 'campB';
    snapA.resolve();
    const bannerA = await pBannerA;

    assert.strictEqual(bannerA, null,
      'late snapshotBanner(campA) returns null after switching to campB');
    assert.strictEqual(localStorage.getItem('campaign-studio.gitless-notice.campB'), null,
      'late snapshotBanner(campA) must NOT stamp campB gitless localStorage flag');
    assert.strictEqual(localStorage.getItem('campaign-studio.gitless-notice.campA'), null,
      'detached campA banner must NOT stamp campA flag either');
    assert.ok(fetched.every((u) => /\/campaign\/campA$/.test(u)),
      'snapshotBanner(campA) fetched campA, not campB');

    // Now visiting campB renders campB's gitless notice normally!
    const bannerB = await S.snapshotBanner('campB');
    assert.ok(bannerB, 'campB still gets its one-time gitless notice');
    assert.strictEqual(localStorage.getItem('campaign-studio.gitless-notice.campB'), '1');
  });

  await ok('sim tab clears projectIndex on switch and drops stale campA /simulation/projects', async () => {
    global.document = newPage();
    const projA = deferred();
    global.fetch = async (url) => {
      if (/\/campaign\/campA\/simulation$/.test(url)) {
        return { ok: true, status: 200, text: async () => JSON.stringify({
          clock: { week: 1, season: 'spring' },
          factions: [{ id: 'fA', name: 'Faction A', kind: 'guild', resources: {} }],
          rumors: [], events: [], chronicles: [], places: [], projects: []
        }) };
      }
      if (/\/campaign\/campB\/simulation$/.test(url)) {
        return { ok: true, status: 200, text: async () => JSON.stringify({
          clock: { week: 2, season: 'summer' },
          factions: [{ id: 'fB', name: 'Faction B', kind: 'guild', resources: {} }],
          rumors: [], events: [], chronicles: [], places: [], projects: []
        }) };
      }
      if (/\/campaign\/campA\/simulation\/projects$/.test(url)) {
        await projA.promise;
        return { ok: true, status: 200, text: async () => JSON.stringify({
          projects: [{ id: 'pA', faction_id: 'fA', title: 'Camp A Secret', status: 'active', progress: 1, target: 4 }]
        }) };
      }
      if (/\/campaign\/campB\/simulation\/projects$/.test(url)) {
        return { ok: true, status: 200, text: async () => JSON.stringify({ projects: [] }) };
      }
      if (/\/campaign\/(campA|campB)$/.test(url)) {
        return { ok: true, status: 200, text: async () => JSON.stringify({ git: true }) };
      }
      if (/\/jobs$/.test(url)) {
        return { ok: true, status: 200, text: async () => JSON.stringify({ running: null, queued: [], last_finished: {} }) };
      }
      return { ok: true, status: 200, text: async () => '{}' };
    };

    const sec = document.querySelector('.tab-section[data-tab="sim"]');
    S.state.campaign = 'campA';
    S.state.activeTab = 'sim';
    // Also set campA's lastHeld to verify it doesn't leak into campB
    S.state.lastHeld = { campaign: 'campA', held: ['Faction A'] };
    await S.tabs.sim(sec);

    // Immediately switch to campB while campA's projects fetch is still pending
    S.state.campaign = 'campB';
    await S.tabs.sim(sec);
    await flush(4);

    // campA's projects arrive late
    projA.resolve();
    await flush(6);

    assert.strictEqual(sec.textContent.indexOf('Camp A Secret'), -1,
      'stale campA projects must not render into campB');
    assert.strictEqual(sec.querySelector('.held-banner'), null,
      'campA lastHeld banner must not render in campB');
  });

  await ok('out-of-order chronicle responses do not overwrite the newer week selection', async () => {
    global.document = newPage();
    const week1Def = deferred();
    global.fetch = async (url) => {
      if (/\/simulation$/.test(url)) {
        return { ok: true, status: 200, text: async () => JSON.stringify({
          clock: { week: 2, season: 'spring' },
          factions: [{ id: 'f1', name: 'Guild', kind: 'guild', resources: {} }],
          rumors: [], events: [], places: [], projects: [],
          chronicles: [{ week: 1, title: 'One' }, { week: 2, title: 'Two' }]
        }) };
      }
      if (/\/simulation\/chronicle\/1$/.test(url)) {
        await week1Def.promise;
        return { ok: true, status: 200, text: async () => JSON.stringify({ markdown: 'STALE WEEK 1 BODY' }) };
      }
      if (/\/simulation\/chronicle\/2$/.test(url)) {
        return { ok: true, status: 200, text: async () => JSON.stringify({ markdown: 'FRESH WEEK 2 BODY' }) };
      }
      if (/\/simulation\/projects$/.test(url)) {
        return { ok: true, status: 200, text: async () => JSON.stringify({ projects: [] }) };
      }
      if (/\/campaign\/ashfall$/.test(url)) {
        return { ok: true, status: 200, text: async () => JSON.stringify({ git: true }) };
      }
      if (/\/jobs$/.test(url)) {
        return { ok: true, status: 200, text: async () => JSON.stringify({ running: null, queued: [], last_finished: {} }) };
      }
      return { ok: true, status: 200, text: async () => '{}' };
    };

    const sec = document.querySelector('.tab-section[data-tab="sim"]');
    S.state.campaign = 'ashfall';
    S.state.activeTab = 'sim';
    await S.tabs.sim(sec);
    await flush(4);

    const sel = sec.querySelector('.chron-select');
    // Select week 1 (slow), then immediately select week 2 (fast)
    sel.value = '1';
    sel.fire('change');
    sel.value = '2';
    sel.fire('change');
    await flush(4);
    assert.ok(/FRESH WEEK 2 BODY/.test(sec.querySelector('.chronicle').textContent));

    // Now stale week 1 resolves late
    week1Def.resolve();
    await flush(4);
    assert.ok(/FRESH WEEK 2 BODY/.test(sec.querySelector('.chronicle').textContent),
      'stale week 1 response must not overwrite week 2');
    assert.strictEqual(/STALE WEEK 1 BODY/.test(sec.querySelector('.chronicle').textContent), false);
  });

  if (failed) {
    console.error(`\n${failed} campaign-switch-races test(s) failed`);
    process.exit(1);
  }
  console.log('\nall campaign-switch-races tests passed');
  process.exit(0);
}

main();
