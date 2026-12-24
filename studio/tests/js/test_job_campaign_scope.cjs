/* Regression tests for Ticket 94: runJob's job watch and the queue
   banner's Cancel button send the campaign the job was submitted against
   as the `campaign` query scope, and a server 409 (a stale job id acted
   on across the campaign switcher) is surfaced as an error panel — never
   folded into the poll's retry budget or its restart story.
   Run with: node studio/tests/js/test_job_campaign_scope.cjs */

'use strict';
const path = require('path');
const assert = require('assert');
const { boot, newPage, installFetch, flush } = require('./minidom.cjs');

global.StudioLogTail = require(path.join(__dirname, '..', '..', 'static', 'js', 'logtail.js'));

// capture BEFORE boot() stubs setTimeout with an unref'd wrapper: the
// real timer is what keeps this process alive across the 1 s watch tick
// the cancel flow needs (minidom.cjs's flush() does the same capture).
const realSetTimeout = setTimeout;

const { S } = boot(['sim']);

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

async function main() {
  await ok('the job watch and the banner cancel send the campaign scope', async () => {
    global.document = newPage();
    S.state.campaign = 'ashfall';
    S.state.activeTab = 'sim';
    let polls = 0;
    const QUEUED = { id: 'j-scope', kind: 'sim-design', campaign: 'ashfall',
      status: 'queued', position: 1, log_tail: [], result: null, error: null };
    const CANCELLED = { id: 'j-scope', kind: 'sim-design', campaign: 'ashfall',
      status: 'cancelled', log_tail: [], result: null,
      error: 'Cancelled while queued.' };
    const fetchLog = installFetch([
      { method: 'GET', match: (u) => /\/simulation$/.test(u),
        reply: () => ({ __status: 404, error: 'no sim' }) },
      { method: 'GET', match: (u) => /\/jobs$/.test(u),
        reply: () => ({ running: null, queued: [], last_finished: {} }) },
      { method: 'POST', match: (u) => /\/simulation\/design$/.test(u),
        reply: () => ({ job_id: 'j-scope', queued: true, queue_position: 1 }) },
      // the scope IS part of the pinned route: a poll or cancel WITHOUT
      // ?campaign=ashfall misses and answers the loud 404
      { method: 'GET',
        match: (u) => u.indexOf('/api/jobs/j-scope?campaign=ashfall') === 0,
        reply: () => { polls += 1; return polls === 1 ? QUEUED : CANCELLED; } },
      { method: 'POST',
        match: (u) => u.indexOf('/api/jobs/j-scope/cancel?campaign=ashfall') === 0,
        reply: () => ({ id: 'j-scope', status: 'cancelled' }) },
    ]);
    const sec = document.querySelector('.tab-section[data-tab="sim"]');
    await S.tabs.sim(sec);
    await flush();

    sec.querySelector('.design-premise').value = 'A river toll war';
    sec.querySelector('.design-run').click();
    await flush(3);
    confirmModal();
    await flush(8);
    const banner = document.querySelector('.queue-banner');
    assert.ok(banner, 'queued banner rendered from the scoped poll');
    banner.querySelector('.queue-cancel').click();
    // the watch settles on its next 1 s interval tick, on real timers
    await new Promise((resolve) => realSetTimeout(resolve, 1300));
    await flush(8);

    const poll = fetchLog.filter((e) => e.method === 'GET' &&
      e.url.indexOf('/api/jobs/j-scope') === 0);
    assert.ok(poll.length >= 1, 'the watch polled the job');
    assert.ok(poll.every((e) => e.url.indexOf('campaign=ashfall') !== -1),
      'every poll carries the campaign scope: ' +
      JSON.stringify(poll.map((e) => e.url)));
    const cancel = fetchLog.find((e) => e.method === 'POST' &&
      e.url.indexOf('/api/jobs/j-scope/cancel') === 0);
    assert.ok(cancel, 'the banner cancel was sent');
    assert.ok(cancel.url.indexOf('campaign=ashfall') !== -1,
      'the cancel carries the campaign scope: ' + cancel.url);
    assert.ok(toastsOfKind('info').some((t) => /cancelled/i.test(t)),
      'the cancelled watch still lands its quiet note');
  });

  await ok('a 409 campaign mismatch ends the watch with the server message, once', async () => {
    global.document = newPage();
    S.state.campaign = 'ashfall';
    S.state.activeTab = 'sim';
    let polls = 0;
    const fetchLog = installFetch([
      { method: 'GET', match: (u) => /\/simulation$/.test(u),
        reply: () => ({ __status: 404, error: 'no sim' }) },
      { method: 'GET', match: (u) => /\/jobs$/.test(u),
        reply: () => ({ running: null, queued: [], last_finished: {} }) },
      { method: 'POST', match: (u) => /\/simulation\/design$/.test(u),
        reply: () => ({ job_id: 'j-stale', queued: false, queue_position: 0 }) },
      { method: 'GET',
        match: (u) => u.indexOf('/api/jobs/j-stale?campaign=ashfall') === 0,
        reply: () => {
          polls += 1;
          return { __status: 409,
            error: 'job j-stale belongs to campaign siltvale, not ashfall' };
        } },
    ]);
    const sec = document.querySelector('.tab-section[data-tab="sim"]');
    await S.tabs.sim(sec);
    await flush();

    sec.querySelector('.design-premise').value = 'A river toll war';
    sec.querySelector('.design-run').click();
    await flush(3);
    confirmModal();
    await flush(12);

    const panel = sec.querySelector('.design-error');
    assert.ok(panel &&
      panel.textContent.indexOf('belongs to campaign siltvale') !== -1,
      'the mismatch is surfaced with the server message: ' +
      (panel ? panel.textContent : 'NO PANEL'));
    assert.strictEqual(polls, 1,
      'the mismatch ends the watch immediately — no retry storm');
    assert.ok(toastsOfKind('error').some((t) => /Design failed/.test(t)),
      'the refusal reads as the run failing, not as success');
    assert.strictEqual(toastsOfKind('ok').length, 0,
      'no green success toast on a refused watch');
  });

  if (failed) {
    console.error(`\n${failed} job-campaign-scope test(s) failed`);
    process.exit(1);
  }
  console.log('\nall job-campaign-scope tests passed');
}

main();
