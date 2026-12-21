/* Campaign Studio — core.js
   Defines window.Studio: the API helper, job polling, safe markdown,
   the confirm modal, toasts, and the tab system.
   Loaded first; every tab file only touches window.Studio. */
(function () {
  'use strict';

  const Studio = {
    state: { campaigns: [], campaign: null, activeTab: 'maps' },
    tabs: {}
  };
  window.Studio = Studio;

  /* ---------- text + DOM helpers ---------- */

  // esc is THE escaping rule (js/esc.js) — everything server- or LLM-derived
  // goes through it or textContent before touching innerHTML
  const esc = window.StudioEsc.esc;

  function el(html) {
    const tpl = document.createElement('template');
    tpl.innerHTML = String(html).trim();
    // first element ONLY: multi-root content must be built as separate
    // S.el() calls or the rest is silently dropped
    const node = tpl.content.firstElementChild;
    if (!node) throw new Error('el(): template produced no element');
    return node;
  }

  // log-tail boxes under forms: open() clears and shows, push() appends a
  // line and keeps the view scrolled to the newest. The box keeps the same
  // capped tail the server's job log does — jobs.py's LOG_CAP (40), the
  // ring logtail.js documents — because a chatty 30-minute week run used
  // to append every line for the life of the watch and grow the DOM
  // without bound (ticket 69). The newest 40 lines are the useful window;
  // the full log stays in the job record server-side.
  const LOG_BOX_CAP = 40;

  Studio.makeLogBox = function (boxEl) {
    const lines = [];
    function render() {
      boxEl.textContent = lines.length ? lines.join('\n') + '\n' : '';
      boxEl.scrollTop = boxEl.scrollHeight;
    }
    return {
      open() {
        lines.length = 0;
        boxEl.classList.remove('hidden');
        boxEl.textContent = '';
      },
      push(line) {
        lines.push(stripAnsi(String(line == null ? '' : line)));
        if (lines.length > LOG_BOX_CAP) lines.shift();
        render();
      }
    };
  };

  // The headless generators color their console output; the job logs stream
  // the raw lines, and a <pre> renders the SGR codes as visible "[32m[39m"
  // junk (ticket 39b). Strip real CSI sequences AND the stripped-ESC
  // leftovers ("[32m") — one choke point for every log box in the app.
  const ANSI_RE = /\u001b\[[0-9;]*[A-Za-z]|\[[0-9;]{1,8}m/g;
  function stripAnsi(s) {
    return s.replace(ANSI_RE, '');
  }
  Studio.stripAnsi = stripAnsi;

  // The one job-run flow shared by every form that POSTs a job: disable the
  // button, clear the error box, open the log, POST, poll (log lines pushed
  // as they arrive), toast doneMsg(result) on success. On failure: an
  // errorPanel in errBox + a failLabel toast, and the error is RETHROWN so
  // the caller can remember or decorate it. The button re-enables either
  // way unless reenable === false (callers that gate the button on their
  // own state re-enable in their own catch).
  //
  // Queue awareness (ticket 02): while the job sits in the campaign's FIFO
  // queue, errBox shows a banner with its position and a Cancel button; the
  // log gets one line per position change. Cancelling is a deliberate user
  // act, so it ends the watch with a note, not an error panel.
  Studio.runJob = async function (o) {
    if (o.btn) o.btn.disabled = true;
    if (o.errBox) o.errBox.innerHTML = '';
    if (o.log && o.log.open) o.log.open();
    let lastPosition = null;
    let jobCamp = null;        // the job's campaign, captured at submit time
    const dropBanner = () => {
      lastPosition = null;
      if (o.errBox) o.errBox.innerHTML = '';
    };
    const onJob = (job) => {
      if (!o.errBox) return;
      if (job.status !== 'queued') {
        if (lastPosition !== null) dropBanner();
        return;
      }
      const pos = (job.position != null) ? job.position : 0;
      if (pos === lastPosition) return;
      lastPosition = pos;
      const where = (pos === 0) ? 'next in line — it runs when the current job finishes'
        : ('behind ' + pos + ' job' + (pos === 1 ? '' : 's') + ' — it runs when its turn comes');
      if (o.log) o.log.push('— queued: ' + where + ' —');
      o.errBox.innerHTML = '';
      const banner = el(
        '<div class="queue-banner" role="status"><span class="queue-text">Queued: ' +
        esc(where) + '</span> <button type="button" class="btn queue-cancel">Cancel</button></div>');
      banner.querySelector('.queue-cancel').addEventListener('click', () => {
        const b = banner.querySelector('.queue-cancel');
        b.disabled = true;
        b.textContent = 'Cancelling…';
        // A refused cancel (409: the job left the queue and is running or
        // finished) used to be swallowed — the button stuck at
        // "Cancelling…", the refusal was invisible, and the job spent to
        // completion looking cancelled (ticket 63). On a refusal the
        // button comes back and the toast says nothing was cancelled; on
        // success the poll's cancelled rejection delivers the quiet note.
        Studio.cancelJob(job.id, jobCamp).catch((err) => {
          b.disabled = false;
          b.textContent = 'Cancel';
          toast('Cancel refused' +
            (err && err.error ? ': ' + err.error : '') +
            ' — nothing was cancelled and the job runs to completion.',
            'error');
        });
      });
      o.errBox.appendChild(banner);
    };
    try {
      const resp = await api(o.path, { method: 'POST', body: o.body });
      if (!resp || !resp.job_id) throw { status: 0, error: 'Server returned no job_id' };
      // The job's own campaign, from the path it was submitted against
      // (ticket 94): the watch and the banner's cancel pass it back as the
      // `campaign` scope, so acting on a stale id across a campaign switch
      // is refused server-side (409) instead of answered — while a switch
      // mid-watch does NOT false-positive (the captured name follows the
      // job, not the switcher).
      const campMatch = /\/api\/campaign\/([^/?]+)/.exec(o.path || '');
      jobCamp = campMatch ? decodeURIComponent(campMatch[1]) : null;
      const result = await pollJob(resp.job_id,
        o.log ? (line) => o.log.push(line) : null, o.timeoutMs, onJob, jobCamp);
      dropBanner();
      if (o.doneMsg) {
        toast(typeof o.doneMsg === 'function' ? o.doneMsg(result) : o.doneMsg, 'ok');
      }
      return result;
    } catch (err) {
      dropBanner();
      if (err && err.cancelled) {
        if (o.errBox) o.errBox.innerHTML = '';
        if (o.log) o.log.push('— cancelled before it started —');
        toast('Job cancelled — it was still queued, nothing ran.', 'info');
        throw err;
      }
      if (o.errBox) {
        o.errBox.innerHTML = '';
        o.errBox.appendChild(errorPanel(err));
      }
      if (o.failLabel) {
        toast(o.failLabel + (err && err.error ? ': ' + err.error : ''), 'error');
      }
      throw err;
    } finally {
      if (o.btn && o.reenable !== false) o.btn.disabled = false;
    }
  };

  function fmtInt(value) {
    const n = Number(value);
    if (value === '' || value == null || Number.isNaN(n)) return String(value == null ? '' : value);
    return n.toLocaleString();
  }

  /* ---------- API ---------- */

  async function api(path, opts) {
    opts = opts || {};
    const init = { method: opts.method || 'GET', headers: {} };
    if (opts.body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(opts.body);
    }
    // opts.timeoutMs (rare — callers must opt in): a ceiling on the WAIT.
    // Aborting the fetch does not cancel the server-side work, so anything
    // using this must say so in what it shows the user (the design form does).
    let abort = null;
    if (opts.timeoutMs) {
      abort = new AbortController();
      init.signal = abort.signal;
    }
    const timer = abort
      ? setTimeout(() => abort.abort(), opts.timeoutMs) : null;
    let res, text;
    try {
      res = await fetch(path, init);
      text = await res.text();
    } catch (e) {
      if (abort && e && e.name === 'AbortError') {
        const n = opts.timeoutMs >= 60000
          ? Math.round(opts.timeoutMs / 60000) + ' min'
          : Math.round(opts.timeoutMs / 1000) + ' s';
        throw {
          status: 504,
          timedOut: true,
          error: 'Gave up waiting for the studio server after ' + n +
            '. The server-side work is NOT cancelled — it may still finish. ' +
            'Check before retrying.'
        };
      }
      throw {
        status: 0,
        error: 'Cannot reach the studio server (' + (e && e.message ? e.message : 'network error') + ')'
      };
    } finally {
      if (timer) clearTimeout(timer);
    }
    let data = null;
    if (text) {
      try { data = JSON.parse(text); } catch (_) { data = null; }
    }
    if (!res.ok) {
      const msg = (data && data.error) ? data.error : (text || ('HTTP ' + res.status));
      throw { status: res.status, error: msg };
    }
    return data;
  }

  // "12 minutes" / "about 8.8 hours" — one formatter for the poll's
  // give-up copy, so an hour-scale wait never reads "525 minutes"
  function humanWait(ms) {
    const mins = Math.round(ms / 60000);
    if (mins < 90) return mins + ' minutes';
    const hours = mins / 60;
    return 'about ' + (Number.isInteger(hours) ? String(hours)
      : hours.toFixed(1)) + ' hours';
  }

  function pollJob(id, onLog, timeoutMs, onJob, campaign) {
    // A wedged job (engine killed, LLM hanging) must not tick forever: after
    // timeoutMs (default 31 min — a floor for callers that do not size
    // their own watch; the week and forecast runs pass a run-kind-sized
    // ceiling derived from the server's contract, ticket 55) polling gives
    // up with a readable error. The job itself keeps running server-side;
    // reopen this tab after it finishes to see the result. campaign, when
    // given, is sent as the poll's `campaign` scope (ticket 94).
    const giveUpAfter = timeoutMs || (31 * 60 * 1000);
    return new Promise((resolve, reject) => {
      // rotating window — see logtail.js for why anchoring, not indexing
      let logCursor = { seen: 0, last: null };
      let failures = 0;           // one hiccup must not kill a 30-minute watch
      let inFlight = false;       // slow polls must not overlap and double-log
      let settled = false;        // resolve/reject exactly once
      let lastStatus = null;      // the give-up copy names the state it last saw
      const startedAt = Date.now();
      const finish = (fn, arg) => {
        if (settled) return;
        settled = true;
        clearInterval(timer);
        fn(arg);
      };
      const giveUp = () => {
        // queued and running are different stories (ticket 55): a queued
        // job has spent nothing and is not the GM's run wedging — the old
        // copy claimed a run was in flight either way
        const waited = humanWait(giveUpAfter);
        finish(reject, lastStatus === 'queued' ? {
          status: 504,
          error: 'Gave up waiting for the job after ' + waited +
            ' — it was last seen QUEUED (waiting for another run to ' +
            'finish; nothing of yours has started or been spent). It ' +
            'runs when the queue frees; reopen this tab later to see ' +
            'the result.'
        } : {
          status: 504,
          error: 'Gave up waiting for the job after ' + waited +
            ' (it was last seen RUNNING — the studio watchdog will kill ' +
            'it if it is wedged; reopen this tab later to see the ' +
            'outcome before spending anything on a retry)'
        });
      };
      const tick = async () => {
        if (!settled && Date.now() - startedAt > giveUpAfter) {
          giveUp();
          return;
        }
        if (inFlight || settled) return;
        inFlight = true;
        try {
          let job;
          try {
            job = await api('/api/jobs/' + encodeURIComponent(id) +
              (campaign ? '?campaign=' + encodeURIComponent(campaign) : ''));
            failures = 0;
          } catch (err) {
            // a campaign-scope mismatch (409, ticket 94) is final and named
            // by the server: this watch is acting on another campaign's
            // job — surface it, never fold it into the retry budget below
            // or into the restart story
            if (err && err.status === 409) throw err;
            // a gone job (404/410) is final, and the honest story is worse
            // than "unknown job": job records live in the server's memory,
            // so a mid-watch 404 means a restart wiped the registry — the
            // run died with the server, the spend already happened, and no
            // reopen can recover the result (ticket 63; the bare server
            // detail never said so). A transient hiccup gets more ticks.
            if (err && (err.status === 404 || err.status === 410)) {
              throw {
                status: err.status,
                error: 'The studio server no longer knows this job (' +
                  (err.error || 'unknown job') + '). Job records live in ' +
                  'the server\u2019s memory, so this means a restart wiped ' +
                  'the registry: the run died with the server, the spend ' +
                  'already happened, and the result is unrecoverable. ' +
                  'Re-run when the server is back.'
              };
            }
            failures += 1;
            if (failures > 15) {
              // "it may still finish" was a guess stated as comfort: from
              // here the outcome is simply unknown, and if the server is
              // down the record went with it (ticket 63)
              throw { status: 0, error: 'Lost contact with the studio server '
                + 'while waiting for the job — the watch has given up, and '
                + 'whether the job finished is unknown from here. If the '
                + 'server restarted, its in-memory job record went with it '
                + 'and the spend is lost. Reopen this tab and check the '
                + 'queue strip before spending on a retry.' };
            }
            return;
          }
          const merged = StudioLogTail.mergeLogTail(job.log_tail, logCursor);
          logCursor = merged.cursor;
          if (job && job.status) lastStatus = job.status;
          if (typeof onLog === 'function') merged.lines.forEach((line) => onLog(line));
          if (typeof onJob === 'function') onJob(job);
          if (job.status === 'done') {
            finish(resolve, job.result);
          } else if (job.status === 'error') {
            finish(reject, { status: 500, error: job.error || 'Job failed' });
          } else if (job.status === 'cancelled') {
            // dequeued before it ever ran (ticket 02): not a failure — the
            // caller (runJob) reads .cancelled and says so, quietly
            finish(reject, { status: 0, cancelled: true,
              error: 'Job cancelled — it was still queued and never ran' });
          }
        } catch (err) {
          finish(reject, err);
        } finally {
          inFlight = false;
        }
      };
      const timer = setInterval(tick, 1000);
      tick();
    });
  }

  /* ---------- the campaign job queue (ticket 02) ---------- */

  Studio.cancelJob = async function (jobId, campaign) {
    return api('/api/jobs/' + encodeURIComponent(jobId) + '/cancel' +
      (campaign ? '?campaign=' + encodeURIComponent(campaign) : ''),
      { method: 'POST' });
  };

  // The queue strip under the header: what is running (with its wait
  // estimate) and what is queued, for the SELECTED campaign. A GM who
  // reopened the app mid-evening sees the queue they left behind — and a
  // 409's "Blocked by" line has a visible counterpart. Cheap: one small
  // GET on a slow poll, only while a campaign is selected.
  let queueStripTimer = null;
  function renderQueueStrip(snap) {
    const old = document.querySelector('.queue-strip');
    const activeQueued = (snap && Array.isArray(snap.queued))
      ? snap.queued.filter((j) => j && (!j.status || j.status === 'queued'))
      : [];
    const hasRunning = !!(snap && snap.running && snap.running.id);
    if (!hasRunning && !activeQueued.length) {
      if (old) old.remove();
      return;
    }
    const parts = [];
    if (hasRunning) {
      const est = snap.running_estimate;
      parts.push('<strong>Running:</strong> ' + esc(snap.running.kind) +
        (est ? ' <span class="muted">(' + esc(etaText(est)) + ')</span>' : ''));
    }
    activeQueued.forEach((j) => {
      const pos = (j.position != null) ? j.position : '?';
      parts.push('<strong>Queued:</strong> ' + esc(j.kind) +
        ' <span class="muted">(position ' + esc(String(pos)) + ')</span>');
    });
    if (old) { old.remove(); }
    const strip = el('<div class="queue-strip" role="status">' +
      '<div class="queue-strip-inner">' + parts.join(' &middot; ') + '</div></div>');
    const header = document.querySelector('.app-header');
    if (header) header.insertAdjacentElement('afterend', strip);
  }

  function etaText(est) {
    // "typically 8-15 minutes" — the same phrasing the 409s carry; the
    // estimate label is server-computed, the UI only renders it
    const fmt = (s) => (s < 120 ? Math.max(1, Math.round(s)) + ' s'
      : Math.round(s / 60) + ' min');
    const lo = est.low_s, hi = est.high_s;
    if (typeof lo !== 'number' || typeof hi !== 'number') return 'an estimate is not available yet';
    return 'typically ' + (fmt(lo) === fmt(hi) ? fmt(lo) : fmt(lo) + '-' + fmt(hi)) +
      ' — an estimate';
  }

  let queueStripInFlight = false;
  let queuePollSeq = 0;
  function pollQueueStrip() {
    const camp = Studio.state.campaign;
    if (!camp) { renderQueueStrip(null); return; }
    // Sequencing, like pollJob: an older slow response must never land
    // after a newer one rendered (a finished job would briefly resurrect
    // on the strip) or after switching campaigns. One request in the air
    // per campaign selection; snapshots render in the order requested
    // (ticket 30 / P3-35, ticket 85). Exposed for test_core_banners.cjs.
    if (queueStripInFlight) return;
    const seq = queuePollSeq;
    queueStripInFlight = true;
    api('/api/campaign/' + encodeURIComponent(camp) + '/jobs')
      .then((snap) => {
        if (Studio.state.campaign !== camp || seq !== queuePollSeq) return;
        renderQueueStrip(snap);
      })
      .catch(() => {
        if (Studio.state.campaign !== camp || seq !== queuePollSeq) return;
        renderQueueStrip(null);
      })
      .finally(() => {
        if (seq === queuePollSeq) queueStripInFlight = false;
      });
  }

  function resetQueueStrip() {
    queuePollSeq += 1;
    queueStripInFlight = false;
    renderQueueStrip(null);
  }

  Studio.pollQueueStrip = pollQueueStrip;
  Studio.resetQueueStrip = resetQueueStrip;

  /* ---------- history snapshot + conflict recovery ---------- */

  // A failed snapshot means "your change published, but the git undo trail
  // does not have it"; a conflict-parked transaction means "a crashed
  // publication met an external edit and 409-blocks every publication
  // write until you decide". Both are the recovery paths that must never
  // require curl (ticket 30 / P3-34).
  //
  // `unavailable` is neither (ticket 58): git is ABSENT — a designed
  // state on release-bundle installs — so there is no undo trail to
  // recover and no retry that could ever succeed. It renders as a one-time
  // notice per campaign, never a failure banner, never a dead Retry.
  Studio.snapshotBanner = async function (forCamp) {
    const camp = forCamp || Studio.state.campaign;
    if (!camp) return null;
    let txs = [];
    try {
      const summary = await api('/api/campaign/' + encodeURIComponent(camp));
      txs = (summary && summary.publication &&
             Array.isArray(summary.publication.transactions))
        ? summary.publication.transactions : [];
    } catch (_) {
      return null; // advisory: a missing summary never blocks the tab
    }
    // If the user switched campaigns while the summary was in flight, bail
    // BEFORE stamping gitlessNotice()'s one-time localStorage key into a
    // detached DOM node (ticket 85).
    if (Studio.state.campaign !== camp) return null;
    const conflicts = txs.filter((t) => t && t.status === 'conflict');
    const failed = txs.some((t) => t && t.snapshot &&
      t.snapshot.state === 'failed');
    const gitless = txs.some((t) => t && t.snapshot &&
      t.snapshot.state === 'unavailable');
    // gather the renderable pieces first: a gitless state whose one-time
    // notice was already shown renders NOTHING (null, like a clean
    // campaign) — never an empty container
    const parts = [];
    conflicts.forEach((t) => parts.push(conflictBanner(t)));
    if (failed) parts.push(snapshotRetryBanner());
    if (gitless) {
      const notice = gitlessNotice(camp);
      if (notice) parts.push(notice);
    }
    if (!parts.length) return null;
    const host = el('<div class="recovery-banners"></div>');
    parts.forEach((p) => host.appendChild(p));
    return host;
  };

  function snapshotRetryBanner() {
    const banner = el(
      '<div class="snapshot-banner" role="status">' +
        '<span>Your change published, but the <strong>history snapshot</strong> ' +
          'failed &mdash; the git undo trail is missing it.</span>' +
        '<button type="button" class="btn snapshot-retry">Retry snapshot</button>' +
      '</div>');
    const btn = banner.querySelector('.snapshot-retry');
    btn.addEventListener('click', async () => {
      btn.disabled = true;
      await Studio.retrySnapshot();
    });
    return banner;
  }

  // The git-less degrade notice (ticket 58): informational copy, shown
  // ONCE per campaign (the flag is set at first render — it is a notice,
  // not a persistent banner), naming the real situation: changes publish
  // fine, but nothing on this machine can roll them back, so backups are
  // the safety net. No Retry button — it could only ever fail again.
  function gitlessNotice(forCamp) {
    const camp = forCamp || Studio.state.campaign || '';
    const key = 'campaign-studio.gitless-notice.' + camp;
    try {
      if (localStorage.getItem(key)) return null; // already noticed
      localStorage.setItem(key, '1');
    } catch (_) { /* storage unavailable: show it (better than silence) */ }
    const notice = el(
      '<div class="snapshot-banner gitless-notice" role="status">' +
        '<span>This install has no git, so changes have no <strong>undo ' +
          'history</strong> &mdash; they publish fine, but nothing can roll ' +
          'them back. <strong>Back up your campaign</strong>: copy the ' +
          'campaign-data folder, or run export.cmd beside launch.cmd ' +
          '(see README.txt).</span>' +
        '<button type="button" class="btn gitless-dismiss">Got it</button>' +
      '</div>');
    notice.querySelector('.gitless-dismiss').addEventListener('click', () => {
      notice.remove();
    });
    return notice;
  }

  // One conflict-parked transaction and its two DM decisions, wired to
  // POST .../publication/resolve: "apply" forces the staged outcome over
  // the external edit, "discard" keeps the live bytes and abandons the
  // transaction. Recovery never chooses by itself — neither does this UI.
  function conflictBanner(t) {
    const files = (Array.isArray(t.conflicts) ? t.conflicts : [])
      .map((f) => '<code>' + esc(String(f)) + '</code>').join(', ');
    const banner = el(
      '<div class="snapshot-banner conflict-banner" role="alert">' +
        '<span>A publication crashed and was <strong>parked as a ' +
          'conflict</strong> &mdash; every publication write is blocked ' +
          'until you decide (transaction <code class="conflict-tx"></code>' +
          (files ? ', external edit to ' + files : '') + '). ' +
          '<strong>Apply</strong> forces the crashed change over the ' +
          'external edit; <strong>keep my edits</strong> abandons it and ' +
          'leaves your files as they are.</span>' +
        '<span>' +
          '<button type="button" class="btn conflict-apply">Apply the crashed change</button> ' +
          '<button type="button" class="btn conflict-discard">Keep my edits</button>' +
        '</span>' +
      '</div>');
    banner.querySelector('.conflict-tx').textContent = String(t.transaction || '?');
    const applyBtn = banner.querySelector('.conflict-apply');
    const discardBtn = banner.querySelector('.conflict-discard');
    const decide = async (resolution, okMsg) => {
      applyBtn.disabled = true;
      discardBtn.disabled = true;
      try {
        await api(campUrl('/publication/resolve'), {
          method: 'POST',
          body: { transaction: t.transaction, resolution: resolution }
        });
        toast(okMsg, 'ok');
        showTab(Studio.state.activeTab); // re-render: the banner reflects the decision
      } catch (err) {
        toast('Resolve failed' + (err && err.error ? ': ' + err.error : ''),
              'error');
        applyBtn.disabled = false;
        discardBtn.disabled = false;
      }
    };
    applyBtn.addEventListener('click', () =>
      decide('apply', 'Conflict resolved — the crashed change was applied.'));
    discardBtn.addEventListener('click', () =>
      decide('discard', 'Conflict resolved — your edited files stand.'));
    return banner;
  }

  Studio.retrySnapshot = async function () {
    try {
      const r = await api(campUrl('/snapshot'), { method: 'POST' });
      const snap = r && r.snapshot;
      if (snap && snap.state === 'failed') {
        toast('Snapshot still failed — see the studio log for the reason.',
              'error');
      } else if (snap && snap.state === 'unavailable') {
        // distinct copy (ticket 58): unavailable is "no git here", not a
        // failure to retry — the change itself published fine
        toast('No undo trail on this install: git is not available, so ' +
              'history snapshots are off. The change itself published fine.',
              'info');
      } else {
        toast('History snapshot committed — the undo trail is whole again.', 'ok');
      }
    } catch (err) {
      toast('Snapshot retry failed' +
        (err && err.error ? ': ' + err.error : ''), 'error');
    }
    showTab(Studio.state.activeTab); // re-render: the banner reflects the retry
  };

  /* ---------- markdown (escape FIRST, then a minimal subset) ---------- */

  function mdInline(s) {
    // s is already HTML-escaped by md(). Protect `code` spans first so
    // *stars* or [[links]] inside inline code are never styled (ticket 86).
    const codes = [];
    const masked = s.replace(/`([^`]+)`/g, (_, inner) => {
      const idx = codes.length;
      codes.push('<code>' + inner + '</code>');
      return '\u0000CODE' + idx + '\u0000';
    });
    return masked
      .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
      .replace(/\*([^*\n]+)\*/g, '<em>$1</em>')
      // vault wiki-links render as their display text here (the real links
      // live in Obsidian; chronicles are linkified on write, vault §3)
      .replace(/\[\[([^\]|]+)\|([^\]]+)\]\]/g, '$2')
      .replace(/\[\[([^\]]+)\]\]/g, '$1')
      .replace(/\u0000CODE(\d+)\u0000/g, (_, i) => codes[Number(i)]);
  }

  function mdRowCells(line) {
    // Split pipe cells without breaking [[Target|Display]] wiki-links (ticket 86).
    const trimmed = line.trim().replace(/^\|/, '').replace(/\|$/, '');
    const cells = [];
    let cur = '';
    let inWiki = false;
    for (let i = 0; i < trimmed.length; i++) {
      if (!inWiki && trimmed[i] === '[' && trimmed[i + 1] === '[') {
        inWiki = true;
        cur += '[[';
        i += 1;
      } else if (inWiki && trimmed[i] === ']' && trimmed[i + 1] === ']') {
        inWiki = false;
        cur += ']]';
        i += 1;
      } else if (!inWiki && trimmed[i] === '|') {
        cells.push(cur.trim());
        cur = '';
      } else {
        cur += trimmed[i];
      }
    }
    cells.push(cur.trim());
    return cells;
  }
  const mdIsTableRow = (line) => /^\s*\|.*\|\s*$/.test(line);
  const mdIsSepRow = (cells) =>
    cells.length > 0 && cells.every((c) => c === '' || /^:?-{2,}:?$/.test(c));

  function md(text) {
    const lines = esc(text).replace(/\r\n/g, '\n').split('\n');
    const out = [];
    let para = [];

    const flushPara = () => {
      if (para.length) {
        out.push('<p>' + para.map(mdInline).join('<br>') + '</p>');
        para = [];
      }
    };

    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      const t = line.trim();

      // pipe table: a pipe row followed by another pipe row (chronicle roll tables)
      if (mdIsTableRow(line) && i + 1 < lines.length && mdIsTableRow(lines[i + 1])) {
        flushPara();
        const head = mdRowCells(line);
        const second = mdRowCells(lines[i + 1]);
        let j = i + 1;
        if (mdIsSepRow(second)) j = i + 2;
        const rows = [];
        while (j < lines.length && mdIsTableRow(lines[j])) {
          rows.push(mdRowCells(lines[j]));
          j += 1;
        }
        let html = '<div class="table-scroll"><table class="md-table"><thead><tr>' +
          head.map((c) => '<th>' + mdInline(c) + '</th>').join('') +
          '</tr></thead><tbody>';
        rows.forEach((r) => {
          html += '<tr>';
          for (let k = 0; k < head.length; k++) html += '<td>' + mdInline(r[k] || '') + '</td>';
          html += '</tr>';
        });
        html += '</tbody></table></div>';
        out.push(html);
        i = j;
        continue;
      }

      let m;
      if ((m = t.match(/^(#{1,3})\s+(.+)$/))) {
        flushPara();
        const lvl = m[1].length;
        out.push('<h' + lvl + '>' + mdInline(m[2]) + '</h' + lvl + '>');
        i += 1;
        continue;
      }
      if (/^(-{3,}|\*{3,}|_{3,})$/.test(t)) {
        flushPara();
        out.push('<hr>');
        i += 1;
        continue;
      }
      if (t === '') { flushPara(); i += 1; continue; }
      para.push(line);
      i += 1;
    }
    flushPara();
    return out.join('\n');
  }

  /* ---------- modal + toasts ---------- */

  // The modal header states what the click does: spenders keep the
  // credits header; accepts/discards/staging pass their own — "This
  // costs real credits" on an accept was a false claim (the meter never
  // moves) (ticket 39d).
  function trapModalFocus(overlay, onEscape) {
    const prevFocus = document.activeElement;
    overlay.addEventListener('keydown', (ev) => {
      if (ev.key === 'Escape') {
        if (typeof ev.stopPropagation === 'function') ev.stopPropagation();
        if (onEscape) onEscape();
        return;
      }
      if (ev.key === 'Tab') {
        const focusables = Array.from(
          overlay.querySelectorAll('button, input, select, textarea, a[href], [tabindex]:not([tabindex="-1"])')
        ).filter((el) => !el.disabled);
        if (!focusables.length) return;
        const idx = focusables.indexOf(document.activeElement);
        if (typeof ev.preventDefault === 'function') ev.preventDefault();
        const next = ev.shiftKey
          ? focusables[(idx <= 0 ? focusables.length : idx) - 1]
          : focusables[(idx + 1) % focusables.length];
        if (next && typeof next.focus === 'function') next.focus();
      }
    });
    return function restoreFocus() {
      if (prevFocus && typeof prevFocus.focus === 'function' && prevFocus.isConnected) {
        try { prevFocus.focus(); } catch (_) {}
      }
    };
  }

  function confirmRun(message, title) {
    return new Promise((resolve) => {
      const root = document.getElementById('modal-root');
      const overlay = el(
        '<div class="modal-overlay">' +
          '<div class="modal" role="dialog" aria-modal="true" aria-label="Confirm">' +
            '<h3 class="modal-title">' +
              esc(title || 'This costs real credits') + '</h3>' +
            '<p class="modal-body">' + esc(message) + '</p>' +
            '<div class="modal-actions">' +
              '<button type="button" class="btn" data-act="cancel">Cancel</button>' +
              '<button type="button" class="btn btn-primary" data-act="confirm">Confirm</button>' +
            '</div>' +
          '</div>' +
        '</div>'
      );
      let restoreFocus = () => {};
      const done = (answer) => { overlay.remove(); restoreFocus(); resolve(answer); };
      overlay.addEventListener('click', (ev) => {
        const act = ev.target && ev.target.getAttribute ? ev.target.getAttribute('data-act') : null;
        if (act === 'confirm') done(true);
        else if (act === 'cancel') done(false);
        else if (ev.target === overlay) done(false);
      });
      restoreFocus = trapModalFocus(overlay, () => done(false));
      root.appendChild(overlay);
      const btn = overlay.querySelector('[data-act="confirm"]');
      if (btn) btn.focus();
    });
  }

  function toast(msg, kind) {
    const host = document.getElementById('toasts');
    if (!host) return;
    const cls = kind === 'error' ? 'toast-error' : (kind === 'info' ? 'toast-info' : 'toast-ok');
    const t = el('<div class="toast ' + cls + '"></div>');
    t.textContent = String(msg == null ? '' : msg);
    host.appendChild(t);
    setTimeout(() => {
      t.classList.add('toast-gone');
      setTimeout(() => t.remove(), 350);
    }, 4200);
  }

  /* ---------- URL helpers ---------- */

  function campUrl(suffix, camp) {
    const c = (camp !== undefined ? camp : Studio.state.campaign) || '';
    return '/api/campaign/' + encodeURIComponent(c) + (suffix || '');
  }

  function fileUrl(rel) {
    const clean = String(rel || '').replace(/^\/+/, '');
    const encoded = clean ? clean.split('/').map(encodeURIComponent).join('/') : '';
    return '/campaign-file/' + encodeURIComponent(Studio.state.campaign || '') + '/' + encoded;
  }

  function cssEsc(value) {
    const s = String(value == null ? '' : value);
    if (typeof CSS !== 'undefined' && typeof CSS.escape === 'function') return CSS.escape(s);
    return s.replace(/["\\]/g, '\\$&');
  }

  /* ---------- campaign search (header) ---------- */

  let searchPanel = null;

  function closeSearch() {
    if (searchPanel) { searchPanel.remove(); searchPanel = null; }
  }

  function highlightMatch(text, q) {
    // find the hit on the RAW text, then escape the three pieces separately:
    // escape-first can match INSIDE an entity ("amp" hits "&amp;") and mangles
    // the display; matching raw and escaping per segment cannot
    const idx = text.toLowerCase().indexOf(String(q).toLowerCase());
    if (!q || idx < 0) return esc(text);
    return esc(text.slice(0, idx)) + '<mark>' + esc(text.substr(idx, q.length)) +
      '</mark>' + esc(text.slice(idx + q.length));
  }

  function renderSearchResults(body, q, data) {
    const results = (data && Array.isArray(data.results)) ? data.results : [];
    body.innerHTML = '';
    if (!results.length) {
      body.appendChild(emptyState('Nothing matches "' + q + '".'));
      return;
    }
    body.appendChild(el(
      '<p class="search-count">' + results.length + ' hit' +
      (results.length === 1 ? '' : 's') + '</p>'));
    const list = el('<ul class="search-results"></ul>');
    results.forEach((r) => {
      list.appendChild(el(
        '<li class="search-hit">' +
          '<div class="search-hit-head">' +
            '<span class="pill search-kind search-kind-' + esc(r.kind) + '">' +
              esc(r.kind) + '</span>' +
            '<span class="review-file">' + esc(r.file) + ':' +
              esc(String(r.line)) + '</span>' +
          '</div>' +
          (r.context ? '<div class="search-context">' + esc(r.context) + '</div>' : '') +
          '<div class="search-text">' + highlightMatch(r.text || '', q) + '</div>' +
        '</li>'
      ));
    });
    body.appendChild(list);
  }

  function runSearch(q) {
    if (!Studio.state.campaign) {
      toast('No campaign selected — nothing to search.', 'error');
      return;
    }
    closeSearch();
    const panel = el(
      '<section class="search-panel" role="region" aria-label="Search results">' +
        '<header class="search-head">' +
          '<span class="search-title">Search</span>' +
          '<strong class="search-q"></strong>' +
          '<button type="button" class="btn search-close" aria-label="Close search">&times;</button>' +
        '</header>' +
        '<div class="search-body"><p class="loading">Searching…</p></div>' +
      '</section>'
    );
    panel.querySelector('.search-q').textContent = q;
    panel.querySelector('.search-close').addEventListener('click', closeSearch);
    document.body.appendChild(panel);
    searchPanel = panel;
    const body = panel.querySelector('.search-body');
    api(campUrl('/search?q=' + encodeURIComponent(q)))
      .then((data) => {
        if (searchPanel === panel) renderSearchResults(body, q, data);
      })
      .catch((err) => {
        if (searchPanel !== panel) return;
        body.innerHTML = '';
        body.appendChild(errorPanel(err));
      });
  }

  /* ---------- shared UI fragments ---------- */

  function errorPanel(err, hint) {
    const status = err && err.status;
    const msg = err && err.error ? err.error : String(err);
    let hintHtml = '';
    if (hint) hintHtml = '<p class="error-hint">' + esc(hint) + '</p>';
    else if (status === 501) hintHtml = '<p class="error-hint">Not implemented yet &mdash; this arrives in a later wave.</p>';
    else if (status === 0) hintHtml = '<p class="error-hint">Is the studio server running?</p>';
    else if (status === 422) hintHtml = '<p class="error-hint">Generation is fed or refused &mdash; the ground data it needs is missing.</p>';
    return el(
      '<div class="error-panel" role="alert"><strong>Error' +
      (status ? ' ' + esc(status) : '') + '</strong> ' + esc(msg) + hintHtml + '</div>'
    );
  }

  function emptyState(msg) {
    return el('<div class="empty-state">' + esc(msg) + '</div>');
  }

  /* The durable failed-job surface for a form section (ticket 41 for maps,
     extended to every panel that runs a job kind). Rendered from the
     campaign-jobs snapshot's last_finished record (newest finished job of
     the kind): status error shows what failed and its error tail, any
     later finished run of that kind replaces it — a section error dies
     with the page no longer, and a failure the page never saw (server
     restart, another tab, a timeout while the strip was up) still shows. */
  function renderSectionError(slot, job, what) {
    if (!slot) return;
    slot.innerHTML = '';
    if (!job || job.status !== 'error') return;
    const detail = String(job.error || '').trim();
    slot.appendChild(el(
      '<div class="form-error section-error">' +
        '<strong>The last ' + esc(what) + ' failed.</strong> ' +
        (detail ? esc(detail) + ' ' : '') +
        'Fix what it names (a retry hint is often in the message) and run ' +
        'the form again — a finished run clears this note.' +
      '</div>'
    ));
  }

  function noCampaign() {
    return el(
      '<div class="empty-state">' +
        'No campaign selected. Click <strong>+ New</strong> in the header to ' +
        'create one, or pick one from the Campaign list. New here? The ' +
        '<a href="/tutorial" target="_blank" rel="noopener">first-campaign ' +
        'tutorial</a> turns an evening at the keyboard into days or weeks ' +
        'of world history.' +
      '</div>'
    );
  }

  /* The fetch half of the failed-run surface (ticket 63, sim/sessions
     joining the maps/world pattern): read the campaign-jobs snapshot's
     last_finished record for ONE job kind and render it through
     renderSectionError. Advisory: the jobs read failing never blocks the
     panel it decorates. */
  Studio.wireSectionError = function (slot, kind, what) {
    if (!slot) return;
    api(campUrl('/jobs')).then((snap) => {
      if (!slot.isConnected) return;
      Studio.renderSectionError(slot, snap && snap.last_finished &&
        snap.last_finished[kind], what);
    }).catch(() => {});
  };

  /* ---------- help modal (header ? button) ---------- */

  function helpModal() {
    const root = document.getElementById('modal-root');
    const overlay = el(
      '<div class="modal-overlay">' +
        '<div class="modal" role="dialog" aria-modal="true" aria-label="About Campaign Studio">' +
          '<h3 class="modal-title">What is this?</h3>' +
          '<p class="modal-body">Campaign Studio is a localhost workbench for ' +
            'a D&amp;D campaign&rsquo;s world: generate maps, grow lore, and ' +
            'simulate factions week by week. You are the DM &mdash; everything ' +
            'the machine produces is a <em>proposal</em> until you approve it ' +
            'in the Review tab.</p>' +
          '<ul class="help-tabs">' +
            '<li><strong>Maps</strong> &mdash; generate a world from a seed, then city and battlemap scenes (Foundry-ready).</li>' +
            '<li><strong>World Building</strong> &mdash; geography, timeline, naming voice; generates backstory as pending lore.</li>' +
            '<li><strong>Agent Simulation</strong> &mdash; the faction sandbox: create factions, <em>Propose week N</em>, then accept or discard the proposal. <em>Review the goals</em> and <em>Forecast the next weeks</em> stage projections you steer with &mdash; neither is canon until you say so.</li>' +
            '<li><strong>Knowledge</strong> &mdash; what is true and who may know it: approved facts, the DM briefing, and what the party has been told.</li>' +
            '<li><strong>Review</strong> &mdash; one queue: nothing enters the campaign until you approve it.</li>' +
          '</ul>' +
          '<p class="modal-body"><strong>First campaign?</strong><br>' +
            '1. Click <strong>+ New</strong> and name it<br>' +
            '2. Maps &rarr; <em>Generate a world</em> with any seed<br>' +
            '3. Maps &rarr; map a burg, roll a battlemap scene<br>' +
            '4. World Building &rarr; <em>Generate backstory</em>, approve it in Review<br>' +
            '5. Agent Simulation &rarr; <em>Create a simulation</em>, then ' +
            '<em>Propose week 1</em> &mdash; accepting the proposal advances ' +
            'the canon clock</p>' +
          '<p class="modal-body">The first campaign is an evening, not a ' +
            'quick setup: days or weeks of world history, compressed into a ' +
            'few hours at the keyboard &mdash; each long step says its ' +
            'expected duration before it starts. Full walkthrough with ' +
            'troubleshooting: ' +
            '<a href="/tutorial" target="_blank" rel="noopener">the tutorial</a> ' +
            '(also at <code>docs/for-new-gms/TUTORIAL.md</code> in the repo). Something not ' +
            'booting? Run <code>python studio/doctor.py</code>.</p>' +
          '<p class="modal-body"><strong>Export</strong> is a command, not a ' +
            'button: <code>python studio/export_campaign.py &lt;campaign&gt;</code> ' +
            'writes a zip of the whole campaign (with a hash manifest). The ' +
            'Foundry-ready <code>.uvtt</code> files drop from the Maps tab as ' +
            'each map finishes.</p>' +
          '<div class="modal-actions">' +
            '<button type="button" class="btn btn-primary" data-act="close">Close</button>' +
          '</div>' +
        '</div>' +
      '</div>'
    );
    let restoreFocus = () => {};
    const done = () => { overlay.remove(); restoreFocus(); };
    overlay.addEventListener('click', (ev) => {
      const act = ev.target && ev.target.getAttribute ? ev.target.getAttribute('data-act') : null;
      if (act === 'close' || ev.target === overlay) done();
    });
    restoreFocus = trapModalFocus(overlay, done);
    root.appendChild(overlay);
    overlay.querySelector('[data-act="close"]').focus();
  }

  /* ---------- setup health strip (doctor, quick mode) ---------- */

  // checks worth a line on the page: anything required that fails, plus the
  // optional LLM key (lore generation and live weeks silently need it).
  // vale/week-run are advisory noise for a first run — the doctor CLI has them.
  function setupStripRelevant(check) {
    if (!check || check.ok) return false;
    return !!check.required || check.name === 'llm key';
  }

  function renderSetupStrip(reportData) {
    const old = document.querySelector('.setup-strip');
    if (old) old.remove();
    const checks = (reportData && Array.isArray(reportData.checks))
      ? reportData.checks.filter(setupStripRelevant) : [];
    if (!checks.length) return;
    const strip = el(
      '<div class="setup-strip" role="status">' +
        '<div class="setup-strip-inner">' +
          '<div class="setup-items"></div>' +
          '<div class="setup-foot">' +
            '<span class="muted">Full check: <code>python studio/doctor.py</code></span>' +
            '<button type="button" class="btn setup-dismiss" aria-label="Dismiss setup notes">Dismiss</button>' +
          '</div>' +
        '</div>' +
      '</div>'
    );
    const items = strip.querySelector('.setup-items');
    checks.forEach((c) => {
      items.appendChild(el(
        '<p class="setup-item"><span class="pill setup-pill">' + esc(c.name) + '</span> ' +
          esc(c.detail) +
          (c.fix ? ' <span class="muted">Fix: ' + esc(c.fix) + '</span>' : '') +
        '</p>'
      ));
    });
    strip.querySelector('.setup-dismiss').addEventListener('click', () => {
      strip.remove();
      try { sessionStorage.setItem('studio-setup-dismissed', '1'); } catch (_) {}
    });
    const header = document.querySelector('.app-header');
    if (header) header.insertAdjacentElement('afterend', strip);
  }

  function checkSetup() {
    try { if (sessionStorage.getItem('studio-setup-dismissed')) return; } catch (_) {}
    api('/api/doctor?quick=1')
      .then(renderSetupStrip)
      .catch(() => {}); // a missing doctor never blocks the page
  }

  function loading(msg) {
    return el('<div class="loading">' + esc(msg || 'Loading…') + '</div>');
  }

  /* ---------- tab system ---------- */

  let renderSeq = 0;

  function showTab(name) {
    const seq = ++renderSeq;
    Studio.state.activeTab = name;
    try { localStorage.setItem('campaign-studio.tab', name); } catch (_) {} // survives reloads
    document.querySelectorAll('.tab').forEach((btn) => {
      const active = btn.getAttribute('data-tab') === name;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-selected', active ? 'true' : 'false');
    });
    document.querySelectorAll('.tab-section').forEach((sec) => {
      sec.classList.toggle('active', sec.getAttribute('data-tab') === name);
    });
    const section = document.querySelector('.tab-section[data-tab="' + cssEsc(name) + '"]');
    if (!section) return;
    section.innerHTML = '';
    const render = Studio.tabs[name];
    if (typeof render !== 'function') {
      section.appendChild(emptyState('This tab has no renderer registered.'));
      return;
    }
    Promise.resolve(render(section)).catch((err) => {
      if (seq !== renderSeq) return; // stale render from an earlier tab/campaign
      section.innerHTML = '';
      section.appendChild(errorPanel(err));
    });
  }

  /* ---------- boot ---------- */

  async function refreshCampaigns(prefer) {
    const select = document.getElementById('campaign-select');
    try {
      const data = await api('/api/campaigns');
      // display order, not slug order — "The Cinder Vale" sorted last
      // under "R" was slug sorting showing through (ticket 39f)
      const list = ((data && Array.isArray(data.campaigns)) ? data.campaigns : [])
        .slice()
        .sort((a, b) => String(a.title || a.name)
          .localeCompare(String(b.title || b.name)));
      Studio.state.campaigns = list;
      select.innerHTML = '';
      if (!list.length) {
        Studio.state.campaign = null;
        select.appendChild(el('<option value="">No campaigns found</option>'));
      } else {
        let picked = null;
        list.forEach((c) => {
          const opt = el(
            '<option value="' + esc(c.name) + '">' + esc(c.title || c.name) + '</option>'
          );
          if (prefer && c.name === prefer) { opt.selected = true; picked = c.name; }
          select.appendChild(opt);
        });
        if (!picked) {
          select.firstChild.selected = true;
          picked = list[0].name;
        }
        Studio.state.campaign = picked;
        // a reload used to reset to the first campaign (found 2026-09-25)
        try { localStorage.setItem('campaign-studio.campaign', picked); } catch (_) {}
      }
    } catch (err) {
      select.innerHTML = '';
      select.appendChild(el('<option value="">Unavailable</option>'));
      Studio.state.campaign = null;
      const section = document.querySelector('.tab-section.active');
      if (section) {
        section.innerHTML = '';
        section.appendChild(errorPanel(err, 'The campaign list could not be loaded.'));
      }
      return false;
    }
    return true;
  }

  function newCampaignModal(onCreated) {
    const root = document.getElementById('modal-root');
    const overlay = el(
      '<div class="modal-overlay">' +
        '<form class="modal" role="dialog" aria-modal="true" aria-label="New campaign">' +
          '<h3 class="modal-title">New campaign</h3>' +
          '<p class="modal-body">A campaign is a folder of files under ' +
            '<code>campaigns/&lt;name&gt;/</code> in this checkout &mdash; ' +
            'portable by zip, editable by hand.</p>' +
          '<div class="modal-fields">' +
            '<label class="field"><span class="field-label">Name (lowercase, hyphens)</span>' +
              '<input type="text" class="input" id="new-camp-name" ' +
                'placeholder="e.g. ember-coast" autocomplete="off" spellcheck="false"></label>' +
            '<label class="field"><span class="field-label">Title (optional)</span>' +
              '<input type="text" class="input" id="new-camp-title" ' +
                'placeholder="e.g. The Ember Coast" autocomplete="off" spellcheck="false"></label>' +
          '</div>' +
          '<div class="modal-actions">' +
            '<button type="button" class="btn" data-act="cancel">Cancel</button>' +
            '<button type="submit" class="btn btn-primary" data-act="create">Create</button>' +
          '</div>' +
          '<div class="modal-error form-error"></div>' +
        '</form>' +
      '</div>'
    );
    let restoreFocus = () => {};
    const done = () => { overlay.remove(); restoreFocus(); };
    overlay.addEventListener('click', (ev) => {
      const act = ev.target && ev.target.getAttribute ? ev.target.getAttribute('data-act') : null;
      if (act === 'cancel' || ev.target === overlay) done();
    });
    restoreFocus = trapModalFocus(overlay, done);
    const createBtn = overlay.querySelector('[data-act="create"]');
    overlay.querySelector('form').addEventListener('submit', (ev) => {
      ev.preventDefault();
      if (createBtn && createBtn.disabled) return;
      const name = overlay.querySelector('#new-camp-name').value.trim();
      const title = overlay.querySelector('#new-camp-title').value.trim();
      if (!name) { toast('Give the campaign a name first.', 'info'); return; }
      if (createBtn) createBtn.disabled = true;
      api('/api/campaigns', { method: 'POST', body: { name: name, title: title } })
        .then((created) => {
          done();
          toast('Campaign created: ' + (created.title || created.name) +
                ' — next: generate a world on the Maps tab', 'ok');
          if (onCreated) onCreated(created);
        })
        .catch((err) => {
          if (createBtn) createBtn.disabled = false;
          // the toast alone was missable: keep the dialog open with the
          // reason inline so a refused name is never a silent no-op
          const box = overlay.querySelector('.modal-error');
          if (box) { box.innerHTML = ''; box.appendChild(errorPanel(err)); }
          toast((err && err.error) ? err.error : 'Campaign could not be created.', 'error');
        });
    });
    root.appendChild(overlay);
    overlay.querySelector('#new-camp-name').focus();
  }

  async function init() {
    document.getElementById('tab-bar').addEventListener('click', (ev) => {
      const btn = ev.target.closest('.tab');
      if (btn) showTab(btn.getAttribute('data-tab'));
    });

    const select = document.getElementById('campaign-select');
    select.addEventListener('change', () => {
      Studio.state.campaign = select.value || null;
      try { localStorage.setItem('campaign-studio.campaign', select.value); } catch (_) {}
      closeSearch(); // results belong to the campaign that was searched
      resetQueueStrip(); // never show the previous campaign's queue
      pollQueueStrip();
      showTab(Studio.state.activeTab); // campaign switch re-renders the active tab
    });

    const newBtn = document.getElementById('new-campaign-btn');
    if (newBtn) {
      newBtn.addEventListener('click', () => {
        newCampaignModal((created) => {
          refreshCampaigns(created.name).then((ok) => {
            if (ok) showTab(Studio.state.activeTab);
          });
        });
      });
    }

    const helpBtn = document.getElementById('help-btn');
    if (helpBtn) helpBtn.addEventListener('click', helpModal);

    const searchForm = document.getElementById('header-search');
    const searchInput = document.getElementById('search-input');
    if (searchForm && searchInput) {
      searchForm.addEventListener('submit', (ev) => {
        ev.preventDefault();
        const q = searchInput.value.trim();
        if (!q) {
          toast('Type something to search for first.', 'info');
          return;
        }
        runSearch(q);
      });
    }
    document.addEventListener('keydown', (ev) => {
      if (ev.key === 'Escape') {
        if (document.querySelector('.modal-overlay')) return;
        closeSearch();
      }
    });

    let remembered = null;
    try { remembered = localStorage.getItem('campaign-studio.campaign'); } catch (_) {}
    // restore the remembered tab, but only if it is still a real tab — a
    // renamed section must never boot into "this tab has no renderer"
    try {
      const rememberedTab = localStorage.getItem('campaign-studio.tab');
      if (rememberedTab &&
          document.querySelector('.tab[data-tab="' + cssEsc(rememberedTab) + '"]')) {
        Studio.state.activeTab = rememberedTab;
      }
    } catch (_) {}
    const campaignsOk = await refreshCampaigns(remembered);
    if (campaignsOk) showTab(Studio.state.activeTab);
    // a failed list left the error panel in the active section: rendering a
    // tab now would wipe it with 'No campaign selected' advice that cannot
    // work while the server is down
    checkSetup(); // fire-and-forget: the strip appears only if setup is incomplete
    // the job-queue strip (ticket 02): a slow poll while a campaign is
    // selected — what is running, what is queued, and the honest wait
    queueStripTimer = setInterval(pollQueueStrip, 5000);
    pollQueueStrip();
  }

  /* ---------- exports ---------- */
  // Honest durations, single-sourced (ticket 01 wrote the copy; ticket 16
  // gave it one home; ticket 55 re-measured it): every NUMBER the UI
  // shows about how long something takes reads from here, so a
  // re-measured estimate is updated once. 'a few minutes' stays prose in
  // place — it carries no number that can contradict another string.
  // docs/for-new-gms/TUTORIAL.md mirrors these in prose.
  Studio.DURATIONS = {
    // re-measured 2026-10-23 (ticket 55): a full-roster week runs
    // 60-90 minutes wall-clock — ticket 01's 10-20 was the 2026-10-01
    // number, before the consistency and rewrite passes landed
    minutesPerWeekLow: 60,
    minutesPerWeekHigh: 90,
    minutesPerWeek: 75,   // the honest midpoint; the band is low-to-high
    band: function (weeks) {
      return Math.round(weeks * this.minutesPerWeekLow) + '\u2013' +
        (weeks * this.minutesPerWeekHigh) + ' minutes';
    },
    approx: function (weeks) {
      return (weeks * this.minutesPerWeek) + ' minutes';
    },
    weekRun: '60\u201390 minutes'  // one live week, roster-dependent
  };
  Studio.esc = esc;
  Studio.el = el;
  Studio.fmtInt = fmtInt;
  Studio.api = api;
  Studio.stringList = function (items, cls) {
    return '<ul class="findings-list' + (cls ? ' ' + esc(cls) : '') + '">' +
      items.map((f) => '<li>' + esc(String(f)) + '</li>').join('') + '</ul>';
  };
  // refresh a tab's content only if the user is still looking at it (and
  // still on the same campaign, when camp is passed): a job finishing
  // server-side must not yank the DM across tabs or wipe a different
  // campaign's live form (ticket 85).
  Studio.rerenderIfCurrent = function (name, camp) {
    if (camp != null && Studio.state.campaign !== camp) return;
    if (Studio.state.activeTab === name) showTab(name);
  };
  Studio.renderSeq = function () { return renderSeq; };

  Studio.pollJob = pollJob;
  Studio.md = md;
  Studio.confirmRun = confirmRun;
  Studio.toast = toast;
  Studio.campUrl = campUrl;
  Studio.fileUrl = fileUrl;
  Studio.errorPanel = errorPanel;
  Studio.emptyState = emptyState;
  Studio.renderSectionError = renderSectionError;
  Studio.noCampaign = noCampaign;
  Studio.helpModal = helpModal;
  Studio.loading = loading;
  Studio.showTab = showTab;
  // exposed for studio/tests/js/test_campaign_select_order.cjs (39f/g)
  Studio.refreshCampaigns = refreshCampaigns;

  document.addEventListener('DOMContentLoaded', init);
}());
