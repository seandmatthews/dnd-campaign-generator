/* Campaign Studio — sessions.js
   Sessions tab (session-notes-to-changes): paste rough notes after a
   session, draft suggested consequences (manually or via the metered
   extractor), review each card beside its supporting quotation, and
   prepare the selected subset as ONE proposal. The proposal itself is
   reviewed and accepted on the Simulation tab — the same single
   pending-proposal slot every other flow uses. */
(function () {
  'use strict';
  const S = window.Studio;

  const KIND_LABEL = {
    history_event: 'history',
    resource_change: 'resource',
    field_change: 'fact',
    knowledge_fact: 'knowledge',
    party_disclosure: 'disclosure'
  };
  const GRADES = ['none', 'low', 'medium', 'high'];
  const RESOURCES = ['coin', 'muscle', 'legitimacy'];
  const FIELDS = ['goal', 'kind', 'secret', 'species'];

  // "campaign/sid" -> last extraction error: a failure must not read as
  // "no suggestions yet" across re-renders. Cleared on success. A page
  // reload forgets it (the server job log is the durable record).
  const extractFailures = new Map();

  function camp() { return S.campUrl('/'); }

  /* The prepare selection, resolved AFTER the draft save (ticket 11):
     saveDraft serializes the cards in DOM order and the server mints ids
     for the new ones, so POSITION correlates a card with its saved
     suggestion. Cards is [{checked, id}] in panel order (id null for a
     card the DM just added); a checked card resolves to the minted id
     when there is one, its own id otherwise. Pure — pinned by
     studio/tests/js/test_sessions_prepare.cjs. */
  S.prepareSelection = function (cards, savedSuggestions) {
    const saved = Array.isArray(savedSuggestions) ? savedSuggestions : [];
    const out = [];
    (cards || []).forEach(function (c, i) {
      if (!c || !c.checked) return;
      const minted = saved[i] && saved[i].id;
      const id = minted || c.id;
      if (id) out.push(String(id));
    });
    return out;
  };

  /* Pure — plan the draft PUT from the panel's cards BEFORE anything is
     sent (ticket 29): every card serializes in DOM order, because the
     server mints ids for new suggestions positionally and
     prepareSelection resolves checked cards by that same position — the
     body and the minting stay aligned only while one body entry maps to
     one card. A card whose data-id the draft no longer knows is FOREIGN
     (a stale multi-tab render): the plan comes back {foreign: [ids],
     suggestions: null} and the save must abort with a visible error.
     The old silent skip dropped the card and shifted every later card's
     position against the minted ids. Cards look like
     {id, selected, fresh, edits: {field: value}, confirmed: {…},
     visibility} — exactly what the DOM query builds. Pinned by
     studio/tests/js/test_sessions_staging.cjs. */
  S.draftSavePlan = function (cards, suggestions) {
    const known = {};
    (suggestions || []).forEach(function (s) {
      if (s && s.id) known[s.id] = s;
    });
    const foreign = [];
    (cards || []).forEach(function (c) {
      if (c && c.id && !known[c.id] && foreign.indexOf(c.id) === -1) {
        foreign.push(c.id);
      }
    });
    if (foreign.length) return { foreign: foreign, suggestions: null };
    return {
      foreign: [],
      suggestions: (cards || []).map(function (c) {
        c = c || {};
        // an existing card keeps its stored shape; a card without an id
        // is new material (the server mints the id) starting from the
        // blank suggestion it was authored from
        const upd = JSON.parse(JSON.stringify(known[c.id] || c.fresh || {}));
        upd.id = c.id || null;
        upd.selected = !!c.selected;
        Object.keys(c.edits || {}).forEach(function (f) {
          upd[f] = c.edits[f];
        });
        if (c.confirmed && Object.keys(c.confirmed).length) {
          upd.confirmed = Object.assign({}, upd.confirmed, c.confirmed);
        }
        if (c.visibility !== undefined) upd.visibility = c.visibility;
        return upd;
      })
    };
  };

  function pill(text, cls) {
    return '<span class="pill ' + (cls || 'pill-kind') + '">' + S.esc(text) + '</span>';
  }

  function kindPill(kind) {
    return pill(KIND_LABEL[kind] || kind, 'pill-kind');
  }

  /* ---------- suggestion cards ---------- */

  function disclosureSelect(sug, draft, facts, disabled) {
    const cur = sug.fact_id
      ? ('fact:' + sug.fact_id)
      : (sug.fact_suggestion ? ('sug:' + sug.fact_suggestion) : '');
    let opts = '<option value="">— unresolved — pick a fact —</option>';
    const seen = new Set();
    (facts || []).forEach((f) => {
      if (!f || !f.id || f.status === 'superseded') return;
      const val = 'fact:' + f.id;
      seen.add(val);
      const preview = String(f.text || '').slice(0, 80);
      opts += '<option value="' + S.esc(val) + '"' + (cur === val ? ' selected' : '') + '>' +
        S.esc(String(f.id) + (preview ? ' — ' + preview : '')) + '</option>';
    });
    const draftSugs = (draft && Array.isArray(draft.suggestions)) ? draft.suggestions : [];
    draftSugs.forEach((ds) => {
      if (!ds || ds.kind !== 'knowledge_fact' || !ds.id) return;
      const val = 'sug:' + ds.id;
      seen.add(val);
      const preview = String(ds.text || '').slice(0, 80);
      opts += '<option value="' + S.esc(val) + '"' + (cur === val ? ' selected' : '') + '>' +
        S.esc('new fact (' + ds.id + ')' + (preview ? ' — ' + preview : '')) + '</option>';
    });
    if (cur && !seen.has(cur)) {
      const label = sug.fact_id
        ? ('existing fact ' + sug.fact_id)
        : ('new fact from ' + sug.fact_suggestion);
      opts += '<option value="' + S.esc(cur) + '" selected>' + S.esc(label) + '</option>';
    }
    return '<select class="input ssn-disc-target"' + (disabled ? ' disabled' : '') + '>' +
      opts + '</select>';
  }

  function card(sug, draft, sim, facts) {
    const factions = (sim.factions || []);
    const places = (sim.places || []);
    const val = sug.validation || [];
    const findings = sug.findings || [];
    const confirmed = sug.confirmed || {};
    const isRes = sug.kind === 'resource_change';
    const isField = sug.kind === 'field_change';
    const isFact = sug.kind === 'knowledge_fact';
    const isDisc = sug.kind === 'party_disclosure';
    const isHist = sug.kind === 'history_event';
    const accepted = sug.status === 'accepted';
    const prepared = sug.status === 'prepared';

    let head = '<div class="ssn-card-head">' +
      '<label class="ssn-select"><input type="checkbox" class="ssn-check" ' +
      'data-id="' + S.esc(sug.id || '') + '" ' +
      ((sug.selected && !accepted) ? 'checked' : '') +
      (accepted ? ' disabled' : '') + '> <code>' + S.esc(sug.id || 'new') + '</code></label>' +
      kindPill(sug.kind) +
      (accepted ? pill('accepted', 'pill-vis-public') : '') +
      (prepared ? pill('in proposal', 'pill-vis-factions') : '') +
      '</div>';

    let body = '';
    if (isHist) {
      body += '<div class="ssn-field"><label>actor</label>' +
        actorSelect(sug, factions) + '</div>' +
        '<div class="ssn-field ssn-grow"><label>text</label>' +
        '<input type="text" class="input ssn-edit" data-field="text" value="' +
        S.esc(sug.text || '') + '"></div>';
    } else if (isRes) {
      body += '<div class="ssn-field"><label>faction</label>' +
        factionSelect(sug, factions) + '</div>' +
        '<div class="ssn-field"><label>resource</label>' +
        simpleSelect('resource', RESOURCES, sug.resource) + '</div>' +
        '<div class="ssn-field"><label>after</label>' +
        simpleSelect('after', GRADES, sug.after) + '</div>' +
        '<div class="ssn-field"><label>reason</label>' +
        '<input type="text" class="input ssn-edit" data-field="reason" value="' +
        S.esc(sug.reason || '') + '"></div>';
      body += '<div class="ssn-confirm">' +
        '<label><input type="checkbox" class="ssn-confirm-grade" data-id="' + S.esc(sug.id) + '" ' +
        (confirmed.resource_grade ? 'checked' : '') + '> I confirm the exact grade' +
        (sug.expected_before ? ' (was: ' + S.esc(String(sug.expected_before)) + ')' : '') +
        '</label></div>';
    } else if (isField) {
      body += '<div class="ssn-field"><label>faction</label>' +
        factionSelect(sug, factions) + '</div>' +
        '<div class="ssn-field"><label>field</label>' +
        simpleSelect('field', FIELDS, sug.field) + '</div>' +
        '<div class="ssn-field ssn-grow"><label>after</label>' +
        '<input type="text" class="input ssn-edit" data-field="after" value="' +
        S.esc(sug.after || '') + '"></div>' +
        '<div class="ssn-field ssn-grow"><label>reason</label>' +
        '<input type="text" class="input ssn-edit" data-field="reason" value="' +
        S.esc(sug.reason || '') + '"></div>';
    } else if (isFact) {
      body += '<div class="ssn-field ssn-grow"><label>fact text</label>' +
        '<input type="text" class="input ssn-edit" data-field="text" value="' +
        S.esc(sug.text || '') + '"></div>' +
        '<div class="ssn-field"><label>visibility</label>' +
        '<select class="input ssn-vis">' +
        '<option value="dm_only"' + (sug.visibility === 'dm_only' || !sug.visibility ? ' selected' : '') + '>DM only</option>' +
        '<option value="public"' + (sug.visibility === 'public' ? ' selected' : '') + '>public in world</option>' +
        '</select></div>';
      body += '<div class="ssn-confirm">' +
        '<label><input type="checkbox" class="ssn-confirm-vis" data-id="' + S.esc(sug.id) + '" ' +
        (confirmed.knowledge_visibility ? 'checked' : '') + '> I confirm a visibility beyond DM-only</label></div>';
    } else if (isDisc) {
      body += '<div class="ssn-field ssn-grow"><label>discloses</label>' +
        disclosureSelect(sug, draft, facts, accepted) + '</div>';
    }

    // evidence + validation, always visible — the quotation is the point
    const ev = (sug.evidence || [])[0];
    if (ev) {
      body += '<div class="ssn-evidence"><blockquote>' + S.esc(ev.quote || '') +
        '</blockquote><span class="muted">' + S.esc(ev.notes_path || '') +
        ':' + S.esc(String(ev.line_start)) + '-' + S.esc(String(ev.line_end)) + '</span></div>';
    }
    if (val.length) {
      body += S.stringList(val, 'ssn-blockers');
    }
    if (findings.length) {
      body += S.stringList(findings, 'muted');
    }
    if (accepted) {
      body += '<p class="muted">Already canon — corrections go into a new suggestion.</p>';
    }

    return '<article class="panel ssn-card' + (val.length ? ' ssn-card-blocked' : '') +
      (accepted ? ' ssn-card-accepted' : '') + '">' + head + '<div class="ssn-card-body">' + body + '</div></article>';
  }

  function factionSelect(sug, factions) {
    let out = '<select class="input ssn-edit" data-field="faction_id"><option value="">— unresolved —</option>';
    factions.forEach((f) => {
      out += '<option value="' + S.esc(f.id || f) + '"' +
        (sug.faction_id === (f.id || f) ? ' selected' : '') + '>' +
        S.esc(f.name || f.id || f) + '</option>';
    });
    return out + '</select>';
  }

  function actorSelect(sug, factions) {
    let out = '<select class="input ssn-edit" data-field="actor"><option value="">— unresolved —</option>' +
      '<option value="world"' + (sug.actor === 'world' ? ' selected' : '') + '>world</option>';
    factions.forEach((f) => {
      out += '<option value="' + S.esc(f.id || f) + '"' +
        (sug.actor === (f.id || f) ? ' selected' : '') + '>' +
        S.esc(f.name || f.id || f) + '</option>';
    });
    return out + '</select>';
  }

  function simpleSelect(field, options, current) {
    let out = '<select class="input ssn-edit" data-field="' + S.esc(field) + '">';
    options.forEach((o) => {
      out += '<option value="' + S.esc(o) + '"' +
        (String(current) === o ? ' selected' : '') + '>' + S.esc(o) + '</option>';
    });
    return out + '</select>';
  }

  /* ---------- manual drafting (the no-LLM path) ---------- */

  function blankSuggestion(kind) {
    // a fresh card authored by hand: no id yet (the server mints one at
    // save), blockers show until the fields are filled
    const base = { id: null, kind: kind, selected: false, status: 'open',
      confirmed: {}, findings: [], validation: [] };
    if (kind === 'history_event') { base.actor = ''; base.text = ''; base.week = null; }
    if (kind === 'resource_change') {
      base.faction_id = ''; base.resource = ''; base.after = ''; base.reason = '';
    }
    if (kind === 'field_change') {
      base.faction_id = ''; base.field = ''; base.after = ''; base.reason = '';
    }
    if (kind === 'knowledge_fact') { base.text = ''; base.visibility = 'dm_only'; }
    if (kind === 'party_disclosure') { base.fact_id = null; base.fact_suggestion = null; }
    return base;
  }

  function kindPicker(cls, btnLabel, btnCls) {
    let out = '<div class="inline-form ssn-authoring">' +
      '<select class="input ' + cls + '">';
    Object.keys(KIND_LABEL).forEach((k) => {
      out += '<option value="' + S.esc(k) + '">' + S.esc(KIND_LABEL[k]) + '</option>';
    });
    out += '</select>' +
      '<button type="button" class="btn ' + (btnCls || '') + ' ' + cls + '-btn">' +
      S.esc(btnLabel) + '</button></div>';
    return out;
  }

  /* ---------- one session's detail view ---------- */

  async function sessionDetail(root, sid, sim) {
    const base = camp();
    const [detail, knResp] = await Promise.all([
      S.api(base + 'sessions/' + encodeURIComponent(sid)),
      S.api(base + 'knowledge').catch(() => ({ facts: [] }))
    ]);
    const facts = (knResp && Array.isArray(knResp.facts)) ? knResp.facts : [];
    const sess = detail.session;
    const notes = detail.notes || [];
    const drafts = detail.drafts || [];
    const latest = notes[notes.length - 1];
    const notesEl = latest && latest.text
      ? '<pre class="ssn-notes">' +
        latest.text.split('\n').map((ln, i) =>
          '<span class="ssn-line"><span class="ssn-lineno">' + (i + 1) +
          '</span>' + S.esc(ln) + '</span>').join('\n') + '</pre>'
      : '<p class="muted">No notes revision readable.</p>';

    const draft = drafts.length ? drafts[drafts.length - 1] : null;
    let cards = '';
    if (draft) {
      cards = (draft.suggestions || []).map((s) => card(s, draft, sim, facts)).join('');
    }

    const panel = S.el(
      '<div class="tab-root ssn-detail">' +
        '<button type="button" class="btn ssn-back">&larr; All sessions</button>' +
        '<h3 class="panel-title">' + S.esc(sess.title || sid) + '</h3>' +
        '<p class="panel-note muted ssn-meta">session <code>' + S.esc(sid) + '</code> · event week ' +
          S.esc(String(sess.event_week)) +
          (sess.future_reason ? ' · future-dated: ' + S.esc(sess.future_reason) : '') +
          ' · ' + (draft ? 'draft <code>' + S.esc(draft.draft_id) + '</code> (<span class="ssn-rev">revision ' +
            S.esc(String(draft.revision)) + '</span>)' : 'no draft yet') + '</p>' +
        (draft && draft.extraction_findings && draft.extraction_findings.length
          ? '<details class="proposal-findings"><summary>Extraction notes (' +
            draft.extraction_findings.length + ')</summary>' +
            S.stringList(draft.extraction_findings) + '</details>'
          : '') +
        '<div class="ssn-columns">' +
          '<section class="panel"><h4 class="panel-title">Notes (' +
            S.esc(String(notes.length)) + ' revision' + (notes.length === 1 ? '' : 's') +
            ', immutable)</h4>' + notesEl +
            '<div class="ssn-append"><textarea class="input ssn-append-text" rows="3" ' +
            'placeholder="Append a new notes revision (never rewrites the old one)…"></textarea>' +
            '<button type="button" class="btn ssn-append-btn">Append revision</button></div>' +
          '</section>' +
          '<section class="panel ssn-review"><h4 class="panel-title">Suggested changes</h4>' +
            '<div class="ssn-extract-failure"></div>' +
            '<div class="section-error-slot"></div>' +
            '<div class="ssn-cards">' +
              (cards ||
                (draft
                  ? '<p class="muted ssn-empty-note">No suggestions yet — extract from the notes ' +
                    '(costs one metered LLM call) or add cards by hand below.</p>'
                  : '<p class="muted ssn-empty-note">No draft yet — extract from the notes (one ' +
                    'metered LLM call) or start a manual draft:</p>' +
                    kindPicker('ssn-new-kind', 'Start a manual draft'))) +
            '</div>' +
            (draft ? kindPicker('ssn-add-kind', 'Add suggestion') : '') +
            '<div class="inline-form proposal-actions">' +
              '<button type="button" class="btn ssn-extract"' + (latest ? '' : ' disabled') +
              '>Extract changes (metered LLM call)</button>' +
              '<button type="button" class="btn btn-primary ssn-prepare">Prepare selected changes</button>' +
              '<span class="muted form-note">Prepare stages ONE proposal on the ' +
              'Simulation tab — nothing in the campaign changes until you accept it there.</span>' +
            '</div>' +
            '<pre class="log-tail hidden ssn-extract-log"></pre>' +
            '<div class="proposal-error"></div>' +
          '</section>' +
        '</div>' +
      '</div>'
    );
    root.appendChild(panel);

    const errBox = panel.querySelector('.proposal-error');

    // a remembered failed extraction must not read as "no suggestions yet"
    const failBox = panel.querySelector('.ssn-extract-failure');
    const lastFailure = extractFailures.get(
      (S.state.campaign || '') + '/' + sid);
    if (lastFailure && failBox) failBox.appendChild(S.errorPanel(lastFailure));

    // the durable failed-run note (ticket 63, the maps/world pattern):
    // the client-remembered failure above dies with the page — the jobs
    // snapshot's last_finished record survives navigation and reloads
    S.wireSectionError(panel.querySelector('.section-error-slot'),
      'session-extract', 'extract run');

    panel.querySelector('.ssn-back').addEventListener('click', () => S.showTab('sessions'));

    // manual authoring: "Add suggestion" appends a blank card to the
    // existing draft (saved with the next save/prepare); with no draft at
    // all, "Start a manual draft" creates the session's first one
    const addSel = panel.querySelector('.ssn-add-kind');
    if (addSel) {
      panel.querySelector('.ssn-add-kind-btn').addEventListener('click', () => {
        const cardsHost = panel.querySelector('.ssn-cards');
        const emptyNote = cardsHost.querySelector('.ssn-empty-note');
        if (emptyNote) emptyNote.remove();
        const sug = blankSuggestion(addSel.value);
        const cardEl = S.el(card(sug, draft, sim, facts));
        cardEl.__new = sug;
        cardsHost.appendChild(cardEl);
      });
    }
    const newSel = panel.querySelector('.ssn-new-kind');
    if (newSel) {
      const newKindBtn = panel.querySelector('.ssn-new-kind-btn');
      newKindBtn.addEventListener('click', async () => {
        if (newKindBtn.disabled) return;
        const campName = S.state.campaign;
        const base = camp();
        newKindBtn.disabled = true;
        try {
          await S.api(base + 'sessions/' + encodeURIComponent(sid) +
            '/drafts', { method: 'POST',
            body: { suggestions: [blankSuggestion(newSel.value)] } });
          S.toast('Manual draft started — fill in the card, then prepare.', 'ok');
          if (S.state.campaign !== campName) return;
          const host = panel.parentElement;
          host.innerHTML = '';
          await sessionDetail(host, sid, sim);
        } catch (err) {
          if (S.state.campaign === campName) {
            errBox.textContent = (err && err.error) || 'Could not create the draft.';
          }
        } finally {
          newKindBtn.disabled = false;
        }
      });
    }

    // append an immutable notes revision
    const appendBtn = panel.querySelector('.ssn-append-btn');
    appendBtn.addEventListener('click', async () => {
      if (appendBtn.disabled) return;
      const ta = panel.querySelector('.ssn-append-text');
      const text = ta.value.trim();
      if (!text) { S.toast('Write the new notes first.', 'info'); return; }
      const campName = S.state.campaign;
      const base = camp();
      appendBtn.disabled = true;
      try {
        await S.api(base + 'sessions/' + encodeURIComponent(sid) + '/notes', {
          method: 'POST',
          body: { notes: text, expected_revision: sess.revision }
        });
        S.toast('Notes revision appended — the old one is untouched.', 'ok');
        S.rerenderIfCurrent('sessions', campName);
      } catch (err) {
        if (S.state.campaign === campName) {
          errBox.textContent = (err && err.error) || 'Append failed.';
        }
        appendBtn.disabled = false;
      }
    });

    // extract (explicit, metered). Routed through S.runJob so queued runs get
    // the queue banner (alongside the header queue strip), Cancel button, log
    // tail, and honest cancel handling (tickets 63, 86).
    const extractLog = panel.querySelector('.ssn-extract-log');
    panel.querySelector('.ssn-extract').addEventListener('click', async () => {
      const btn = panel.querySelector('.ssn-extract');
      if (btn.disabled) return;
      const campName = S.state.campaign;
      const reqBase = camp();
      btn.disabled = true;
      const ok = await S.confirmRun(
        'Extraction asks the configured model once to map the notes onto ' +
        'suggestions. It spends provider credits (at most two completion ' +
        'attempts, retries metered). The result is a DRAFT — nothing is ' +
        'applied without your review.');
      if (!ok) { btn.disabled = false; return; }
      const failKey = (campName || '') + '/' + sid;
      try {
        const result = await S.runJob({
          path: reqBase + 'sessions/' + encodeURIComponent(sid) + '/extract',
          body: { confirm: true },
          btn: btn, errBox: errBox, log: S.makeLogBox(extractLog),
          failLabel: 'Extraction failed'
        });
        if (!result) return;
        extractFailures.delete(failKey);
        S.toast('Extraction staged ' + (result.suggestions || 0) +
          ' suggestion(s) — review the cards.', 'ok');
        S.rerenderIfCurrent('sessions', campName);
      } catch (err) {
        if (err && err.cancelled) return;
        extractFailures.set(failKey, err);
        if (S.state.campaign === campName) {
          if (failBox) { failBox.innerHTML = ''; failBox.appendChild(S.errorPanel(err)); }
        }
      }
    });

    // save edits + selections (and any NEW cards) as one draft revision
    async function saveDraft() {
      if (!draft) throw { error: 'no draft to save' };
      const cards = [];
      panel.querySelectorAll('.ssn-card').forEach((cardEl) => {
        const check = cardEl.querySelector('.ssn-check');
        const card = {
          id: check.getAttribute('data-id') || null,
          selected: check.checked,
          // a card without an id is new material: the server mints the id
          fresh: cardEl.__new || null,
          edits: {},
          confirmed: {},
          visibility: undefined
        };
        cardEl.querySelectorAll('.ssn-edit').forEach((inp) => {
          card.edits[inp.getAttribute('data-field')] = inp.value;
        });
        const discSel = cardEl.querySelector('.ssn-disc-target');
        if (discSel) {
          const val = String(discSel.value || '');
          if (val.indexOf('fact:') === 0) {
            card.edits.fact_id = val.slice(5);
            card.edits.fact_suggestion = null;
          } else if (val.indexOf('sug:') === 0) {
            card.edits.fact_id = null;
            card.edits.fact_suggestion = val.slice(4);
          } else {
            card.edits.fact_id = null;
            card.edits.fact_suggestion = null;
          }
        }
        const grade = cardEl.querySelector('.ssn-confirm-grade');
        if (grade) card.confirmed.resource_grade = grade.checked;
        const vis = cardEl.querySelector('.ssn-confirm-vis');
        if (vis) card.confirmed.knowledge_visibility = vis.checked;
        const visSel = cardEl.querySelector('.ssn-vis');
        if (visSel) card.visibility = visSel.value;
        cards.push(card);
      });
      const plan = S.draftSavePlan(cards, draft.suggestions);
      if (plan.foreign.length) {
        // a card this draft no longer knows (stale multi-tab render):
        // the PUT must not go out around it — the silent skip shifted
        // every later card's position against the server's minted ids
        // (ticket 29). Flag the cards, tell the DM, save nothing.
        panel.querySelectorAll('.ssn-card').forEach((cardEl) => {
          const id = cardEl.querySelector('.ssn-check').getAttribute('data-id');
          if (id && plan.foreign.indexOf(id) !== -1) {
            cardEl.classList.add('ssn-card-foreign');
          }
        });
        const msg = 'Card ' + plan.foreign.join(', ') + ' is no longer in ' +
          'this draft — it changed in another tab. Reopen the session to ' +
          'resync; nothing was saved.';
        S.toast(msg, 'error');
        // keepView: the prepare handler must not re-render over the
        // highlighted cards
        throw { error: msg, keepView: true };
      }
      return S.api(camp() + 'sessions/' + encodeURIComponent(sid) +
        '/drafts/' + encodeURIComponent(draft.draft_id), {
        method: 'PUT',
        body: { suggestions: plan.suggestions, expected_revision: draft.revision }
      });
    }

    // prepare: save the editor state first, then stage with the revision
    // saveDraft returned — a concurrent edit between the two calls is a
    // 409, never a silently staged older selection. The checked cards are
    // collected BEFORE the save as positions, and their ids resolved from
    // the save's response: a card the DM just added has no id until the
    // save mints one, and it MUST stage with everything else (ticket 11)
    const prepBtn = panel.querySelector('.ssn-prepare');
    prepBtn.addEventListener('click', async () => {
      if (prepBtn.disabled) return;
      const cards = Array.from(panel.querySelectorAll('.ssn-card')).map(
        (cardEl) => {
          const check = cardEl.querySelector('.ssn-check');
          return {
            checked: !!(check && check.checked && !check.disabled),
            id: check ? (check.getAttribute('data-id') || null) : null
          };
        });
      if (!cards.some((c) => c.checked)) {
        errBox.textContent = 'Select at least one suggestion first.';
        return;
      }
      const campName = S.state.campaign;
      const base = camp();
      prepBtn.disabled = true;
      try {
        const saved = await saveDraft();
        // Sync local draft state immediately after saveDraft() succeeds so if
        // /prepare 409s (e.g. awaiting review), a retry sends the new revision
        // and minted suggestion ids instead of hitting a stale-revision 409.
        if (saved && saved.revision != null) {
          draft.revision = saved.revision;
          const revEl = panel.querySelector('.ssn-rev');
          if (revEl) revEl.textContent = 'revision ' + String(saved.revision);
        }
        if (saved && Array.isArray(saved.suggestions)) {
          draft.suggestions = saved.suggestions;
          const cardEls = panel.querySelectorAll('.ssn-card');
          cardEls.forEach((cardEl, idx) => {
            const minted = saved.suggestions[idx] && saved.suggestions[idx].id;
            if (minted) {
              const chk = cardEl.querySelector('.ssn-check');
              if (chk) chk.setAttribute('data-id', String(minted));
              delete cardEl.__new;
            }
          });
        }
        const checked = S.prepareSelection(cards, saved.suggestions);
        if (!checked.length) {
          errBox.textContent =
            'The save returned no ids for the checked cards — nothing staged.';
          return;
        }
        const r = await S.api(base + 'sessions/' + encodeURIComponent(sid) +
          '/prepare', {
          method: 'POST',
          body: {
            selected: checked,
            draft_id: saved.draft_id || draft.draft_id,
            expected_draft_revision: saved.revision
          }
        });
        S.toast('Staged proposal ' + (r.proposal_id || '—') +
          ' — review and accept it on the Simulation tab.', 'ok');
        if (S.state.campaign === campName) S.showTab('sim');
      } catch (err) {
        // The message is placed AFTER the re-render decision: setting
        // errBox first meant the re-render branch wiped its own error
        // (including the draft-revision 409's "reload and reapply"
        // guidance) with nothing left on screen (ticket 30 / P3-33).
        const msg = (err && err.error) || 'Prepare failed.';
        if (err && err.keepView) {
          // already surfaced (toast + highlighted cards) — a re-render
          // would wipe the rows the DM needs to see
          errBox.textContent = msg;
        } else if (err && err.status === 409 && /awaiting review/.test(err.error || '')) {
          errBox.textContent = msg;
          S.toast('A proposal is already pending — review it on the Simulation tab.', 'info');
        } else {
          // re-render: validations changed. The inline box dies with this
          // view, so the failure rides a toast that survives the
          // re-render — and the re-render IS the reload the draft-revision
          // 409 tells the DM to do
          S.rerenderIfCurrent('sessions', campName);
          S.toast('Prepare failed: ' + msg, 'error');
        }
      } finally {
        prepBtn.disabled = false;
      }
    });

    // any edit/confirm/check just marks dirty; the save happens at prepare
  }

  /* ---------- session list + create ---------- */

  async function sessionList(root, sessions) {
    const panel = S.el(
      '<section class="panel">' +
        '<h3 class="panel-title">Sessions</h3>' +
        '<p class="panel-note muted">After play: paste your rough notes (or load them ' +
        'from a file), review the suggested consequences beside their quotations, and ' +
        'publish the chosen changes once. Notes are immutable; nothing applies without ' +
        'your review.</p>' +
        '<div class="ssn-new">' +
          '<label class="field"><span class="field-label">Title</span>' +
            '<input type="text" class="input ssn-new-title" placeholder="e.g. The treasury fire"></label>' +
          '<label class="field ssn-new-notes-field"><span class="field-label">Notes (rough is fine)</span>' +
            '<textarea class="input ssn-new-notes" rows="5" ' +
            'placeholder="The party burned the Mint&rsquo;s warehouse at the east quay…"></textarea></label>' +
          '<label class="field ssn-new-file-field"><span class="field-label">…or load notes from a file</span>' +
            '<input type="file" class="input ssn-new-file" ' +
            'accept=".txt,.md,.markdown,.text,text/plain,text/markdown"></label>' +
          '<div class="inline-form">' +
            '<button type="button" class="btn btn-primary ssn-new-btn">Save session</button>' +
            '<span class="muted form-note">Saving needs no API key. The event week defaults to the current simulation week.</span>' +
          '</div>' +
        '</div>' +
        '<ul class="ssn-list"></ul>' +
        '<div class="proposal-error"></div>' +
      '</section>'
    );
    root.appendChild(panel);

    const ul = panel.querySelector('.ssn-list');
    if (!sessions.length) {
      ul.innerHTML = '<li class="muted">No sessions yet.</li>';
    }
    sessions.forEach((s) => {
      const li = S.el('<li class="ssn-item"><button type="button" class="btn ssn-open">' +
        S.esc(s.title || s.session_id) + '</button> <span class="muted">week ' +
        S.esc(String(s.event_week)) + ' · ' +
        S.esc(String(s.drafts.length)) + ' draft(s) · ' +
        S.esc(String(s.decisions.length)) + ' decision(s)</span></li>');
      li.querySelector('.ssn-open').addEventListener('click', async () => {
        const root2 = li.closest('.tab-root').parentElement;
        root2.innerHTML = '';
        const wrap = S.el('<div class="tab-root"></div>');
        wrap.appendChild(S.loading('Loading session…'));
        root2.appendChild(wrap);
        try {
          const sim = await S.api(camp() + 'simulation');
          wrap.innerHTML = '';
          await sessionDetail(wrap, s.session_id, sim);
        } catch (err) {
          // the detail view renders through two awaited fetches AFTER the
          // list is cleared — without this guard a dead server (or a
          // missing simulation/state.yaml) left a blank tab with only a
          // console error. The standard error panel + Back button render
          // instead (tickets 30 / 86).
          wrap.innerHTML = '';
          const back = S.el('<button type="button" class="btn ssn-back">&larr; All sessions</button>');
          back.addEventListener('click', () => S.showTab('sessions'));
          wrap.appendChild(back);
          wrap.appendChild(S.errorPanel(err));
        }
      });
      ul.appendChild(li);
    });

    const errBox = panel.querySelector('.proposal-error');
    // in-flight disable: a double-click on Save used to fire two POSTs and
    // create two sessions (ticket 63) — one guard around the whole submit
    panel.querySelector('.ssn-new-btn').addEventListener('click', async () => {
      const btn = panel.querySelector('.ssn-new-btn');
      if (btn.disabled) return;
      const title = panel.querySelector('.ssn-new-title').value.trim();
      const notes = panel.querySelector('.ssn-new-notes').value;
      if (!title || !notes.trim()) {
        errBox.textContent = 'A session needs a title and notes — even rough ones.';
        return;
      }
      const campName = S.state.campaign;
      const base = camp();
      btn.disabled = true;
      try {
        const r = await S.api(base + 'sessions', {
          method: 'POST', body: { title: title, notes: notes }
        });
        S.toast('Session saved' + (r.session_id ? ' (' + r.session_id + ')' : '') +
          ' — open it to review changes.', 'ok');
        S.rerenderIfCurrent('sessions', campName);
      } catch (err) {
        if (S.state.campaign === campName) {
          errBox.textContent = (err && err.error) || 'Could not save the session.';
        }
        btn.disabled = false; // a failed save can be retried
      }
    });

    // The CLI import's file path, in-app (seam W6): the picker reads the
    // file client-side into the notes field, so the save POST is exactly
    // the pasted-notes flow — button and CLI produce the same session
    // record. Nothing uploads until Save; nothing is applied at all.
    panel.querySelector('.ssn-new-file').addEventListener('change', async (ev) => {
      const file = ev.target.files && ev.target.files[0];
      if (!file) return;
      try {
        const text = await file.text();
        if (!text.trim()) {
          errBox.textContent = file.name + ' is empty — nothing to load.';
          return;
        }
        panel.querySelector('.ssn-new-notes').value = text;
        const title = panel.querySelector('.ssn-new-title');
        if (!title.value.trim()) {
          const stem = file.name.replace(/\.[^.]+$/, '')
            .replace(/[-_]+/g, ' ').trim();
          if (stem) title.value = stem;
        }
        errBox.textContent = '';
        S.toast('Loaded ' + file.name + ' into the notes field — review it, ' +
          'then Save session.', 'ok');
      } catch (err) {
        errBox.textContent = 'Could not read ' + file.name + '.';
      }
    });
  }

  S.tabs.sessions = async function (container) {
    container.innerHTML = '';
    if (!S.state.campaign) {
      container.appendChild(S.noCampaign());
      return;
    }
    const root = S.el('<div class="tab-root"></div>');
    container.appendChild(root);
    const data = await S.api(camp() + 'sessions');
    await sessionList(root, data.sessions || []);
  };
}());
