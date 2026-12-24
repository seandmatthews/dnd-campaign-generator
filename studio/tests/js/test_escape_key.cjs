/* DOM tests for the global Escape key (ticket 96, pinning what ticket 86
   landed unpinned): a keydown on document closes the header search panel —
   but while a modal overlay is up, Escape must act on the modal, not on
   the panel behind it. core.js's document handler bails when
   .modal-overlay exists, and trapModalFocus stops propagation so the
   keydown never reaches the document handler. Zero dependencies:
     node studio/tests/js/test_escape_key.cjs
   Run by run-tests.py's studio-js-escape-key suite (skipped when node is
   absent). */

'use strict';
const assert = require('assert');
const { boot, installFetch, flush } = require('./minidom.cjs');

const { S } = boot([]);

// init() runs on DOMContentLoaded and needs the header pieces index.html
// carries: the campaign picker (unguarded lookup) and the search form
const select = document.createElement('select');
select.setAttribute('id', 'campaign-select');
document.querySelector('.app-header').appendChild(select);
const searchForm = document.createElement('form');
searchForm.setAttribute('id', 'header-search');
const searchInput = document.createElement('input');
searchInput.setAttribute('id', 'search-input');
searchForm.appendChild(searchInput);
document.querySelector('.app-header').appendChild(searchForm);

installFetch([
  { method: 'GET', match: (u) => /\/api\/campaigns$/.test(u),
    reply: () => ({ campaigns: [{ name: 'ruravaq', title: 'Ruravaq' }] }) },
  { method: 'GET', match: (u) => /\/search\?/.test(u),
    reply: () => ({ results: [] }) },
  { method: 'GET', match: (u) => /\/jobs$/.test(u),
    reply: () => ({ queued: [], running: null }) }
]);

document.fire('DOMContentLoaded');

let failed = 0;
function ok(name, fn) {
  return Promise.resolve()
    .then(fn)
    .then(() => console.log(`  ${name}: OK`))
    .catch((e) => { failed += 1; console.log(`  ${name}: FAIL ${e.message}`); });
}

// the search flow needs a selected campaign: init's refreshCampaigns picked
// the stub's one campaign by now
async function openSearch() {
  await flush();
  document.getElementById('search-input').value = 'kestra';
  document.getElementById('header-search').fire('submit');
  await flush();
  const panel = document.querySelector('.search-panel');
  assert.ok(panel, 'the search panel opened');
  return panel;
}

function clickModalAct(act) {
  // confirmRun listens on the overlay and reads ev.target — and minidom
  // does not bubble clicks, so the event must be fired on the overlay
  // with the button as its target (same as test_copy_claims.cjs)
  const btn = document.querySelector(`[data-act="${act}"]`);
  assert.ok(btn, `the modal has a ${act} button`);
  btn.closest('.modal-overlay').fire('click', { target: btn });
}

async function main() {
  await ok('Escape closes an open search panel when no modal is up', async () => {
    await openSearch();
    document.fire('keydown', { key: 'Escape' });
    assert.strictEqual(document.querySelector('.search-panel'), null,
      'the panel is gone after Escape');
    return null;
  });

  await ok('Escape with a modal open leaves the search panel alone', async () => {
    await openSearch();
    const confirming = S.confirmRun('go?');
    assert.ok(document.querySelector('.modal-overlay'), 'the modal is up');
    document.fire('keydown', { key: 'Escape' });
    assert.ok(document.querySelector('.search-panel'),
      'the panel behind the modal survived');
    assert.ok(document.querySelector('.modal-overlay'),
      'the document handler did not touch the modal either');
    // clean up: answer the modal through its own button
    clickModalAct('confirm');
    assert.strictEqual(await confirming, true);
    return null;
  });

  await ok('the modal consumes Escape (stops propagation) and the panel survives', async () => {
    await openSearch();
    const confirming = S.confirmRun('go?');
    let stopped = 0;
    document.querySelector('.modal-overlay')
      .fire('keydown', { key: 'Escape',
        stopPropagation: () => { stopped += 1; } });
    assert.strictEqual(await confirming, false,
      'Escape on the overlay cancels the confirm');
    assert.strictEqual(stopped, 1,
      'the overlay stops propagation so the document handler never runs');
    assert.ok(document.querySelector('.search-panel'),
      'the panel behind the modal survived');
    return null;
  });

  await ok('once the modal is gone, Escape closes the panel again', async () => {
    assert.ok(document.querySelector('.search-panel'),
      'the panel from the previous case is still up');
    assert.strictEqual(document.querySelector('.modal-overlay'), null,
      'no overlay left to block the handler');
    document.fire('keydown', { key: 'Escape' });
    assert.strictEqual(document.querySelector('.search-panel'), null,
      'the guard releases as soon as the overlay is removed');
    return null;
  });
}

main().then(() => {
  // init() left the queue strip's 5 s poll interval running — nothing else
  // would let this process exit
  if (failed) console.error(`${failed} escape-key test(s) failed`);
  else console.log('all escape-key tests passed');
  process.exit(failed ? 1 : 0);
});
