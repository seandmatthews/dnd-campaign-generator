/* Campaign Studio — world.js
   World Building tab: geography digest, timeline, entities, style editing,
   backstory generation, name helper. */
(function () {
  'use strict';
  const S = window.Studio;

  // Last failed backstory for this campaign: the transient error box dies on
  // tab switch, so re-render shows this. Cleared on success.
  // Remembered last failure per campaign so tab switches don't hide an error
  // or leak one campaign's failure into another.
  const backstoryFailures = new Map(); // campaign -> error

  /* ----- source badges: authored=ink, session=blue, sim:week-N=red ----- */

  function sourcePill(source) {
    const src = String(source == null ? '' : source);
    let cls = 'pill-source-neutral';
    if (src === 'authored') cls = 'pill-source-authored';
    else if (src === 'session') cls = 'pill-source-session';
    else if (/^sim/.test(src)) cls = 'pill-source-sim';
    return '<span class="pill ' + cls + '">' + S.esc(src || 'unknown') + '</span>';
  }

  /* ----- entities: the store may be a list, keyed by name, or grouped by kind ----- */

  function normalizeEntity(e, fallbackKind) {
    e = e || {};
    return {
      name: e.name || e.id || '(unnamed)',
      kind: e.kind || fallbackKind || '',
      note: e.note || e.summary || e.text || e.description || '',
      aliases: Array.isArray(e.aliases) ? e.aliases : [],
      // the backing page's campaign-relative path: entitiesTable keys the
      // click-to-open affordance on it — dropping it here made the feature
      // unreachable from the table (ticket 30 / P2-6)
      file: e.file || null
    };
  }

  function normalizeEntities(raw) {
    const out = [];
    if (Array.isArray(raw)) {
      raw.forEach((e) => out.push(normalizeEntity(e)));
      return out;
    }
    if (raw && typeof raw === 'object') {
      Object.keys(raw).forEach((key) => {
        const v = raw[key];
        if (Array.isArray(v)) {
          v.forEach((e) => out.push(normalizeEntity(e, key)));
        } else if (v && typeof v === 'object') {
          const merged = Object.assign({}, v);
          if (!merged.name) merged.name = key;
          out.push(normalizeEntity(merged));
        } else {
          out.push(normalizeEntity({ name: key, note: v }));
        }
      });
    }
    return out;
  }

  // exported for studio/tests/js/test_world_tab.cjs: the store's three
  // historical shapes (list, keyed, grouped-by-kind) must all carry `file`
  // through, or the entities table loses its click-to-open affordance
  S.normalizeEntities = normalizeEntities;

  function townCount(n) {
    let v = n.towns;
    if (v == null) v = n.town_count;
    if (v == null) v = n.burgs;
    if (v == null) return '—';
    if (Array.isArray(v)) return String(v.length);
    return String(v);
  }

  /* ----- panels ----- */

  function geographyDigest(geo, host) {
    host.innerHTML = '';
    const nations = (geo && Array.isArray(geo.nations)) ? geo.nations : [];
    const burgs = (geo && Array.isArray(geo.burgs)) ? geo.burgs
      : (geo && Array.isArray(geo.major_settlements)) ? geo.major_settlements : [];

    const wrap = S.el('<div class="digest-grid"></div>');

    const natTable = S.el(
      '<div><h4 class="sub-title">Nations</h4><table class="data-table">' +
        '<thead><tr><th>Name</th><th>Culture</th><th>Towns</th></tr></thead><tbody></tbody></table></div>'
    );
    const natBody = natTable.querySelector('tbody');
    if (!nations.length) {
      natBody.appendChild(S.el('<tr><td colspan="3" class="muted">No nations in geography.</td></tr>'));
    }
    nations.forEach((n) => {
      natBody.appendChild(S.el(
        '<tr>' +
          '<td>' + S.esc(n.name || n.title || '(unnamed)') + '</td>' +
          '<td>' + S.esc(n.culture || n.culture_name || '—') + '</td>' +
          '<td>' + S.esc(townCount(n)) + '</td>' +
        '</tr>'
      ));
    });

    const burgTable = S.el(
      '<div><h4 class="sub-title">Burgs</h4><table class="data-table">' +
        '<thead><tr><th>Name</th><th>Nation</th><th>Population</th><th>Port</th></tr></thead><tbody></tbody></table></div>'
    );
    const burgBody = burgTable.querySelector('tbody');
    if (!burgs.length) {
      burgBody.appendChild(S.el('<tr><td colspan="4" class="muted">No burgs in geography.</td></tr>'));
    }
    burgs.forEach((b) => {
      const bp = (b.population != null && b.population !== '') ? b.population
        : (b.population_thousands != null ? b.population_thousands * 1000 : null);
      burgBody.appendChild(S.el(
        '<tr>' +
          '<td>' + S.esc(b.name || '(unnamed)') + '</td>' +
          '<td>' + S.esc(b.nation || b.country || '—') + '</td>' +
          '<td class="num">' + S.esc((bp != null && bp !== '') ? S.fmtInt(bp) : '—') + '</td>' +
          '<td>' + (b.port ? '<span class="pill pill-port">port</span>' : '<span class="muted">—</span>') + '</td>' +
        '</tr>'
      ));
    });

    wrap.appendChild(natTable);
    wrap.appendChild(burgTable);
    host.appendChild(wrap);
  }

  function timelineList(entries, host) {
    host.innerHTML = '';
    if (!entries.length) {
      host.appendChild(S.emptyState('No timeline entries yet.'));
      return;
    }
    const list = S.el('<ul class="timeline"></ul>');
    entries.forEach((e) => {
      const item = S.el(
        '<li class="timeline-entry">' +
          '<div class="entry-when">' +
            '<span class="pill pill-when">' + S.esc(e.when || '?') + '</span>' +
          '</div>' +
          '<div class="entry-main">' +
            '<div class="entry-head"><strong class="entry-title">' + S.esc(e.title || '(untitled)') + '</strong>' +
              sourcePill(e.source) + '</div>' +
            '<p class="entry-text">' + S.esc(e.text || '') + '</p>' +
          '</div>' +
        '</li>'
      );
      list.appendChild(item);
    });
    host.appendChild(list);
  }

  function entitiesTable(entries, host) {
    host.innerHTML = '';
    if (!entries.length) {
      host.appendChild(S.emptyState('No entities recorded yet.'));
      return;
    }
    const scroll = S.el(
      '<div class="table-scroll"><table class="data-table"><thead>' +
        '<tr><th>Name</th><th>Kind</th><th>Note</th><th>Aliases</th></tr>' +
      '</thead><tbody></tbody></table></div>'
    );
    const body = scroll.querySelector('tbody');
    entries.forEach((e) => {
      const row = S.el(
        '<tr' + (e.file ? ' class="entity-row" tabindex="0" role="button" title="Open page"' : '') + '>' +
          '<td class="strong">' + S.esc(e.name) + '</td>' +
          '<td>' + S.esc(e.kind || '—') + '</td>' +
          '<td>' + S.esc(e.note || '—') + '</td>' +
          '<td class="muted">' + S.esc(e.aliases.length ? e.aliases.join(', ') : '—') + '</td>' +
        '</tr>'
      );
      if (e.file) {
        // page-backed: the stem is the URL piece (routes never touch a shell)
        const page = String(e.file).replace(/^lore\/entities\//, '').replace(/\.md$/, '');
        const open = () => openEntityPage(page, host);
        row.addEventListener('click', open);
        row.addEventListener('keydown', (ev) => {
          if (ev.key === 'Enter' || ev.key === ' ') {
            if (typeof ev.preventDefault === 'function') ev.preventDefault();
            open();
          }
        });
      }
      body.appendChild(row);
    });
    host.appendChild(scroll);
    const panel = S.el('<div class="entity-page-host"></div>');
    host.appendChild(panel);
  }

  /* ----- entity page view: the page + its computed backlinks ----- */

  function openEntityPage(page, host) {
    const panel = host.querySelector('.entity-page-host') || host;
    panel.innerHTML = '';
    const box = S.el(
      '<div class="entity-page">' +
        '<div class="entity-page-head">' +
          '<strong class="entity-page-title">' + S.esc(page) + '</strong>' +
          '<button type="button" class="btn entity-page-close">Close</button>' +
        '</div>' +
        '<div class="loading">Loading page…</div>' +
      '</div>'
    );
    box.querySelector('.entity-page-close').addEventListener('click', () => {
      box.remove();
    });
    panel.appendChild(box);
    const body = box.querySelector('.loading');
    S.api(S.campUrl('/lore/pages/' + encodeURIComponent(page))).then((p) => {
      box.innerHTML = '';
      const head = S.el(
        '<div class="entity-page-head">' +
          '<strong class="entity-page-title">' + S.esc(p.name || page) + '</strong>' +
          '<span class="pill pill-when">' + S.esc(p.kind || 'unknown') + '</span>' +
          '<button type="button" class="btn entity-page-close">Close</button>' +
        '</div>'
      );
      head.querySelector('.entity-page-close').addEventListener('click', () => {
        box.remove();
      });
      box.appendChild(head);
      if (p.aliases && p.aliases.length) {
        box.appendChild(S.el('<p class="muted">also: ' +
          S.esc(p.aliases.join(', ')) + '</p>'));
      }
      const article = S.el('<div class="entity-page-body"></div>');
      article.innerHTML = S.md(p.body || p.note || '(empty page)');
      box.appendChild(article);
      const bl = Array.isArray(p.backlinks) ? p.backlinks : [];
      const blBox = S.el('<div class="entity-backlinks"></div>');
      blBox.appendChild(S.el('<h4 class="sub-title">Mentioned in</h4>'));
      if (!bl.length) {
        blBox.appendChild(S.emptyState('Nothing links here yet.'));
      } else {
        const list = S.el('<ul class="backlink-list"></ul>');
        bl.forEach((b) => {
          const li = S.el(
            '<li class="backlink-item">' +
              '<span class="pill search-kind search-kind-' +
                S.esc(b.source_kind) + '">' + S.esc(b.source_kind) + '</span> ' +
              S.esc(b.source_name || b.source_file) +
            '</li>'
          );
          if (b.source_kind === 'chronicle' && S.tabs.sim) {
            // the tab is registered as "sim" — "simulation" never existed,
            // so this click was dead (found 2026-09-25)
            li.style.cursor = 'pointer';
            li.title = 'Read in the Simulation tab';
            li.setAttribute('tabindex', '0');
            li.setAttribute('role', 'button');
            const goSim = () => S.showTab('sim');
            li.addEventListener('click', goSim);
            li.addEventListener('keydown', (ev) => {
              if (ev.key === 'Enter' || ev.key === ' ') {
                if (typeof ev.preventDefault === 'function') ev.preventDefault();
                goSim();
              }
            });
          }
          list.appendChild(li);
        });
        blBox.appendChild(list);
      }
      box.appendChild(blBox);
    }).catch((err) => {
      body.innerHTML = '';
      body.className = '';
      body.appendChild(S.errorPanel(err));
    });
  }

  /* ----- style panel ----- */

  function stylePanel(style, host) {
    host.innerHTML = '';
    const files = (style && typeof style === 'object') ? Object.keys(style) : [];
    if (!files.length) {
      host.appendChild(S.emptyState('No style files in the lore store.'));
      return;
    }
    const wrap = S.el(
      '<div class="form-block">' +
        '<div class="inline-form">' +
          '<label class="field"><span class="field-label">File</span>' +
            '<select class="input style-select"></select></label>' +
        '</div>' +
        '<textarea class="input style-text" rows="10" spellcheck="false"></textarea>' +
        '<div class="form-actions">' +
          '<button type="button" class="btn btn-primary style-save">Save</button>' +
          '<span class="muted form-note">Saves straight into the campaign&rsquo;s files ' +
            '(<code>lore/style/</code>) &mdash; edit with care.</span>' +
        '</div>' +
        '<div class="form-error"></div>' +
      '</div>'
    );
    const select = wrap.querySelector('.style-select');
    const area = wrap.querySelector('.style-text');
    const saveBtn = wrap.querySelector('.style-save');
    const errBox = wrap.querySelector('.form-error');

    files.forEach((f, i) => {
      const opt = S.el('<option value="' + S.esc(f) + '">' + S.esc(f) + '</option>');
      if (i === 0) opt.selected = true;
      select.appendChild(opt);
    });
    let currentFile = files[0];
    let dirty = false;
    area.value = String(style[currentFile] == null ? '' : style[currentFile]);
    area.addEventListener('input', () => {
      dirty = area.value !== String(style[currentFile] == null ? '' : style[currentFile]);
    });

    select.addEventListener('change', async () => {
      const nextFile = select.value;
      if (dirty) {
        const ok = await S.confirmRun(
          'Discard unsaved edits to ' + currentFile + '?',
          'Unsaved edits'
        );
        if (!ok) {
          select.value = currentFile;
          return;
        }
      }
      currentFile = nextFile;
      dirty = false;
      area.value = String(style[currentFile] == null ? '' : style[currentFile]);
    });

    saveBtn.addEventListener('click', async () => {
      const file = select.value;
      if (!file || saveBtn.disabled) return;
      saveBtn.disabled = true;
      errBox.innerHTML = '';
      try {
        await S.api(S.campUrl('/lore/style/' + encodeURIComponent(file)), {
          method: 'PUT',
          body: { text: area.value }
        });
        style[file] = area.value;
        dirty = false;
        S.toast('Saved ' + file, 'ok');
      } catch (err) {
        errBox.innerHTML = '';
        errBox.appendChild(S.errorPanel(err));
        S.toast('Save failed' + (err && err.error ? ': ' + err.error : ''), 'error');
      } finally {
        saveBtn.disabled = false;
      }
    });
    host.appendChild(wrap);
  }

  /* ----- generate backstory ----- */

  /* The durable failed-run note for one lore panel (ticket 46): render
     from the campaign-jobs snapshot's last_finished record of `kind` —
     an error the page never saw (provider timeout, server restart, the
     failure landing while another tab was up) still shows. Advisory: the
     jobs read failing never blocks the panel. */
  function wireSectionError(slot, kind, what) {
    if (!slot) return;
    S.api(S.campUrl('/jobs')).then((snap) => {
      if (!slot.isConnected) return;
      S.renderSectionError(slot, snap && snap.last_finished &&
        snap.last_finished[kind], what);
    }).catch(() => {});
  }

  function backstoryCard(host) {
    const card = S.el(
      '<section class="panel panel-card">' +
        '<h3 class="panel-title">Generate backstory</h3>' +
        '<p class="panel-note">A couple of metered LLM passes (generation + audit): a few minutes, then the entries wait in Review. Constrained to geography + existing lore; output is staged as pending, never auto-applied.</p>' +
        '<div class="form-block">' +
          '<form class="inline-form">' +
            '<label class="field grow"><span class="field-label">Focus</span>' +
              '<input type="text" class="input focus-input" placeholder="e.g. the salt tax riots of the Docks"></label>' +
            '<button type="submit" class="btn btn-primary">Generate</button>' +
          '</form>' +
          '<label class="field auto-accept-field">' +
            '<input type="checkbox" class="input entries-auto-accept">' +
            '<span><strong>Auto-accept</strong> — approve the staged entries into the timeline the moment they land, through the same Review path (only when the run and the full verification ladder are completely clean — any finding leaves it pending for review). Default is off.</span>' +
          '</label>' +
          '<div class="section-error-slot"></div>' +
          '<pre class="log-tail hidden"></pre>' +
          '<div class="form-error"></div>' +
          '<div class="gen-result hidden"></div>' +
        '</div>' +
      '</section>'
    );
    const form = card.querySelector('form');
    const input = card.querySelector('.focus-input');
    const btn = form.querySelector('button[type="submit"]');
    const logBox = card.querySelector('.log-tail');
    const errBox = card.querySelector('.form-error');
    const resultBox = card.querySelector('.gen-result');
    const autoChk = card.querySelector('.entries-auto-accept');
    const errSlot = card.querySelector('.section-error-slot');

    // the durable failed-run note (ticket 41's maps pattern, ticket 46):
    // a provider timeout or any server-side failure used to die with the
    // page — the strip vanished and Review said nothing awaited. The
    // campaign-jobs snapshot's last_finished record remembers it.
    wireSectionError(errSlot, 'lore-entries', 'backstory generation');

    // show a remembered failure from before a tab switch (see above)
    const prevErr = backstoryFailures.get(S.state.campaign);
    if (prevErr) {
      errBox.appendChild(S.errorPanel(prevErr));
    }

    form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      if (btn.disabled) return;
      const camp = S.state.campaign;
      const auto = autoChk && autoChk.checked;
      btn.disabled = true;
      const ok = await S.confirmRun(
        'Generate pending backstory entries with the LLM? This spends API ' +
        'credits and runs a few minutes; the entries land in Review — ' +
        'nothing is applied directly.' +
        (auto ? ' AUTO-ACCEPT is on: the entries are approved into the timeline as soon as they stage.' : '')
      );
      if (!ok) { btn.disabled = false; return; }
      resultBox.classList.add('hidden');
      const log = S.makeLogBox(logBox);
      S.runJob({
        path: '/api/campaign/' + encodeURIComponent(camp) + '/lore/entries',
        body: Object.assign(
          input.value.trim() ? { focus: input.value.trim() } : {},
          { auto_accept: !!auto }),
        btn: btn, errBox: errBox, log: log,
        failLabel: 'Generation failed'
      }).then((result) => {
        if (!result) return;
        backstoryFailures.delete(camp);
        if (S.state.campaign !== camp) return;
        errSlot.innerHTML = '';   // this finished run IS the newest — the note clears now
        const r = result;
        const count = (r.entries != null) ? r.entries : '?';
        const findings = Array.isArray(r.findings) ? r.findings.length : 0;
        resultBox.innerHTML = '';
        if (r.auto_accept === 'approved') {
          resultBox.appendChild(S.el(
            '<div class="success-panel"><strong>' + S.esc(String(count)) + '</strong> entr' +
            (String(count) === '1' ? 'y' : 'ies') + ' generated and AUTO-ACCEPTED into the timeline' +
            ' — ' + S.esc(String(findings)) + ' verification finding' + (findings === 1 ? '' : 's') + ' attached (see the record).' +
            '</div>'
          ));
          S.toast('Backstory generated and auto-accepted', 'ok');
        } else if (r.auto_accept === 'blocked' || r.auto_accept === 'error') {
          resultBox.appendChild(S.el(
            '<div class="success-panel"><strong>' + S.esc(String(count)) + '</strong> entr' +
            (String(count) === '1' ? 'y' : 'ies') + ' staged to Review — auto-accept ' +
            S.esc(String(r.auto_accept === 'blocked' ? 'was blocked by verification findings' : 'failed')) +
            ', so they wait for your decision.</div>'
          ));
          S.toast('Auto-accept skipped — the entries wait in Review', 'info');
        } else {
          resultBox.appendChild(S.el(
            '<div class="success-panel"><strong>' + S.esc(String(count)) + '</strong> entr' +
            (String(count) === '1' ? 'y' : 'ies') + ' staged to Review — ' +
            S.esc(String(findings)) + ' verification finding' + (findings === 1 ? '' : 's') + ' attached.' +
            '</div>'
          ));
          S.toast('Backstory staged to Review', 'ok');
        }
        const go = S.el('<button type="button" class="btn">Go to Review</button>');
        go.addEventListener('click', () => S.showTab('review'));
        resultBox.appendChild(go);
        resultBox.classList.remove('hidden');
      }).catch((err) => {
        if (err && err.cancelled) return;
        backstoryFailures.set(camp, err);
        if (S.state.campaign !== camp) return;
        // this failed run IS the newest of its kind — persist the note now,
        // so it survives tab switches and reloads (the snapshot has it too)
        S.renderSectionError(errSlot, { status: 'error', error: (err && err.error) ||
          String(err) }, 'backstory generation');
      });
    });
    host.appendChild(card);
  }

  /* ----- name helper ----- */

  function nameHelperCard(host) {
    const card = S.el(
      '<section class="panel panel-card">' +
        '<h3 class="panel-title">Name helper</h3>' +
        '<p class="panel-note">Names are drawn from the culture&rsquo;s seed list ' +
          '(<code>lore/style/names-&lt;culture&gt;.txt</code>) and voice excerpts — in-voice, not guaranteed.</p>' +
        '<div class="form-block">' +
          '<form class="inline-form">' +
            '<label class="field"><span class="field-label">Culture</span>' +
              '<input type="text" class="input culture-input" placeholder="e.g. Shadian"></label>' +
            // max mirrors the server's NAME_COUNT_MAX (routers/lore.py) so a
            // legal-looking count cannot 422 at submit
            '<label class="field field-narrow"><span class="field-label">Count</span>' +
              '<input type="number" class="input count-input" min="1" max="30" step="1" value="8"></label>' +
            '<button type="submit" class="btn btn-primary">Suggest names</button>' +
          '</form>' +
          '<div class="form-error"></div>' +
          '<div class="name-results hidden"></div>' +
          '<div class="names-stage hidden">' +
            '<p class="panel-note"><strong>No seed list for this culture yet.</strong> ' +
              'The helper refuses to invent names from nothing (fed-or-refused) — ' +
              'give it 3+ names to draw from, one per line:</p>' +
            '<textarea class="input names-seeds" rows="5" ' +
              'placeholder="e.g. Kestra&#10;Olvane&#10;Dross&#10;Margan"></textarea>' +
            '<div class="inline-form">' +
              '<button type="button" class="btn btn-primary names-stage-btn">Stage seed list</button>' +
            '</div>' +
            '<div class="stage-error"></div>' +
          '</div>' +
        '</div>' +
      '</section>'
    );
    const form = card.querySelector('form');
    const cultureIn = card.querySelector('.culture-input');
    const countIn = card.querySelector('.count-input');
    const btn = form.querySelector('button[type="submit"]');
    const errBox = card.querySelector('.form-error');
    const out = card.querySelector('.name-results');
    const stageBox = card.querySelector('.names-stage');
    const seedsArea = card.querySelector('.names-seeds');
    const stageBtn = card.querySelector('.names-stage-btn');
    const stageErr = card.querySelector('.stage-error');

    form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const culture = cultureIn.value.trim();
      if (!culture || btn.disabled) return;
      const camp = S.state.campaign;
      // 1..30 = the server's NAME_COUNT_MAX (routers/lore.py); a count the
      // server would refuse must never leave the form
      const count = Math.max(1, Math.min(30, Math.floor(Number(countIn.value) || 8)));
      btn.disabled = true;
      const ok = await S.confirmRun(
        'Suggest names with the LLM? This spends a few API credits.'
      );
      if (!ok) { btn.disabled = false; return; }
      errBox.innerHTML = '';
      (async () => {
        return S.api('/api/campaign/' + encodeURIComponent(camp) + '/lore/name', {
          method: 'POST',
          body: { culture: culture, count: count }
        });
      })().then((resp) => {
        if (S.state.campaign !== camp) return;
        const names = (resp && Array.isArray(resp.names)) ? resp.names : [];
        out.innerHTML = '';
        if (!names.length) {
          out.appendChild(S.emptyState('No names came back — the culture list may be empty.'));
        } else {
          names.forEach((n) => {
            out.appendChild(S.el('<span class="pill pill-name">' + S.esc(n) + '</span>'));
          });
        }
        out.classList.remove('hidden');
      }).catch((err) => {
        if (S.state.campaign !== camp) return;
        errBox.innerHTML = '';
        errBox.appendChild(S.errorPanel(err));
        // the fed-or-refused 422 is actionable: offer to stage the seed list
        if (err && err.status === 422 && /names-/.test(err.error || '')) {
          stageBox.classList.remove('hidden');
          if (!seedsArea.value.trim()) seedsArea.focus();
        }
        S.toast('Naming failed' + (err && err.error ? ': ' + err.error : ''), 'error');
      }).finally(() => { btn.disabled = false; });
    });

    stageBtn.addEventListener('click', async () => {
      if (stageBtn.disabled) return;
      const culture = cultureIn.value.trim();
      if (!culture) {
        S.toast('Type the culture name above first.', 'info');
        return;
      }
      const file = 'names-' + culture.toLowerCase() + '.txt';
      stageBtn.disabled = true;
      stageErr.innerHTML = '';
      try {
        await S.api(S.campUrl('/lore/style/' + encodeURIComponent(file)), {
          method: 'POST',
          body: { text: seedsArea.value }
        });
        S.toast('Seed list staged (' + file + ') — Suggest names is ready.', 'ok');
        stageBox.classList.add('hidden');
        errBox.innerHTML = '';
      } catch (err) {
        stageErr.innerHTML = '';
        stageErr.appendChild(S.errorPanel(err));
      } finally {
        stageBtn.disabled = false;
      }
    });
    host.appendChild(card);
  }

  /* ----- write the missing pages (dangling links -> pending drafts) ----- */

  function missingPagesCard(host) {
    const card = S.el(
      '<section class="panel panel-card">' +
        '<h3 class="panel-title">Write the missing pages</h3>' +
        '<p class="panel-note">Dangling wiki-links are generation targets: the ' +
          'pages that mention the name are the grounding, and drafts land in ' +
          'Review &mdash; never applied directly. One metered call per page: ' +
          'a few minutes for a typical run.</p>' +
        '<div class="form-block">' +
          '<div class="missing-targets"><p class="muted">Checking the lore&hellip;</p></div>' +
          '<div class="inline-form">' +
            '<label class="field missing-limit">' +
              '<span class="field-label">Max pages this run</span>' +
              '<input type="number" class="input missing-limit-n" min="1" step="1" value="8" ' +
                'aria-label="Maximum pages to generate this run"></label>' +
            '<button type="button" class="btn btn-primary missing-write" disabled>Write the missing pages</button>' +
          '</div>' +
          '<label class="field auto-accept-field">' +
            '<input type="checkbox" class="input pages-auto-accept">' +
            '<span><strong>Auto-accept</strong> — approve the staged page drafts the moment they land, through the same Review path (only when the run and the full verification ladder are completely clean — any finding leaves it pending for review). Default is off.</span>' +
          '</label>' +
          '<div class="section-error-slot"></div>' +
          '<pre class="log-tail hidden"></pre>' +
          '<div class="form-error"></div>' +
          '<div class="gen-result hidden"></div>' +
        '</div>' +
      '</section>'
    );
    const targetsBox = card.querySelector('.missing-targets');
    const limitInput = card.querySelector('.missing-limit-n');
    const btn = card.querySelector('.missing-write');
    const logBox = card.querySelector('.log-tail');
    const errBox = card.querySelector('.form-error');
    const resultBox = card.querySelector('.gen-result');
    const autoChk = card.querySelector('.pages-auto-accept');
    let targets = [];

    // the durable failed-run note, same as the backstory card (ticket 46)
    wireSectionError(card.querySelector('.section-error-slot'),
      'lore-missing-pages', 'missing-pages generation');

    S.api(S.campUrl('/lore/pages/missing')).then((resp) => {
      targets = (resp && Array.isArray(resp.targets)) ? resp.targets : [];
      targetsBox.innerHTML = '';
      if (!targets.length) {
        targetsBox.appendChild(S.emptyState(
          'No dangling links — type [[Something New]] on an entity page ' +
          '(or in Obsidian) and it shows up here.'));
        return;
      }
      targets.forEach((t) => {
        targetsBox.appendChild(S.el(
          '<span class="pill pill-name" title="' +
            S.esc(String(t.sources.length) + ' page(s) mention it') + '">' +
            S.esc(t.target) + '</span> '));
      });
      btn.disabled = false;
    }).catch((err) => {
      targetsBox.innerHTML = '';
      targetsBox.appendChild(S.errorPanel(err, 'The link index could not be loaded.'));
    });

    btn.addEventListener('click', async () => {
      if (btn.disabled) return;
      const camp = S.state.campaign;
      // the pre-spend throttle: the server accepts {"limit": n} and stops
      // there — without it one click on a 30-dangling-link vault burns the
      // full LLM call ceiling in one go
      const n = Math.max(1, parseInt(limitInput.value, 10) || 1);
      const capped = Math.min(targets.length, n);
      const auto = autoChk && autoChk.checked;
      btn.disabled = true;
      const ok = await S.confirmRun(
        'Generate draft pages for up to ' + capped + ' dangling link' +
        (capped === 1 ? '' : 's') + ' with the LLM? This spends API ' +
        'credits; the drafts land in Review — nothing is applied directly.' +
        (auto ? ' AUTO-ACCEPT is on: the drafts are approved as pages as soon as they stage.' : '')
      );
      if (!ok) { btn.disabled = false; return; }
      resultBox.classList.add('hidden');
      const log = S.makeLogBox(logBox);
      S.runJob({
        path: '/api/campaign/' + encodeURIComponent(camp) + '/lore/pages/missing',
        body: { targets: targets.map((t) => t.target), limit: n,
                auto_accept: !!auto },
        btn: btn, errBox: errBox, log: log,
        failLabel: 'Generation failed'
      }).then((result) => {
        if (!result) return;
        if (S.state.campaign !== camp) return;
        card.querySelector('.section-error-slot').innerHTML = ''; // newest run finished clean
        const r = result;
        const count = (r.pages != null) ? r.pages : '?';
        const findings = Array.isArray(r.findings) ? r.findings.length : 0;
        resultBox.innerHTML = '';
        if (r.auto_accept === 'approved') {
          resultBox.appendChild(S.el(
            '<div class="success-panel"><strong>' + S.esc(String(count)) +
            '</strong> page draft' + (String(count) === '1' ? '' : 's') +
            ' generated and AUTO-ACCEPTED as page' + (String(count) === '1' ? '' : 's') +
            ' — ' + S.esc(String(findings)) +
            ' verification finding' + (findings === 1 ? '' : 's') + ' attached (see the record).</div>'
          ));
          S.toast('Page drafts generated and auto-accepted', 'ok');
        } else if (r.auto_accept === 'blocked' || r.auto_accept === 'error') {
          resultBox.appendChild(S.el(
            '<div class="success-panel"><strong>' + S.esc(String(count)) +
            '</strong> page draft' + (String(count) === '1' ? '' : 's') +
            ' staged to Review — auto-accept ' +
            S.esc(String(r.auto_accept === 'blocked' ? 'was blocked by verification findings' : 'failed')) +
            ', so they wait for your decision.</div>'
          ));
          S.toast('Auto-accept skipped — the drafts wait in Review', 'info');
        } else {
          resultBox.appendChild(S.el(
            '<div class="success-panel"><strong>' + S.esc(String(count)) +
            '</strong> page draft' + (String(count) === '1' ? '' : 's') +
            ' staged to Review — ' + S.esc(String(findings)) +
            ' verification finding' + (findings === 1 ? '' : 's') + ' attached.</div>'
          ));
          S.toast('Page drafts staged to Review', 'ok');
        }
        const go = S.el('<button type="button" class="btn">Go to Review</button>');
        go.addEventListener('click', () => S.showTab('review'));
        resultBox.appendChild(go);
        resultBox.classList.remove('hidden');
      }).catch((err) => {
        if (err && err.cancelled) return;
        if (S.state.campaign !== camp) return;
        S.renderSectionError(card.querySelector('.section-error-slot'),
          { status: 'error', error: (err && err.error) || String(err) },
          'missing-pages generation');
      });
    });
    host.appendChild(card);
  }

  /* ----- authoring lore: the outside-editor pointer (no in-app editor,
     by ruling — this card only points at the folder) ----- */

  function authoringKey(campaign) {
    return 'campaign-studio.authoring-dismissed.' + campaign;
  }

  function authoringDismissed(campaign) {
    try { return localStorage.getItem(authoringKey(campaign)) === '1'; }
    catch (_) { return false; }
  }

  function authoringCard() {
    const card = S.el(
      '<section class="panel panel-card authoring-card">' +
        '<div class="authoring-head">' +
          '<h3 class="panel-title">Authoring lore</h3>' +
          '<button type="button" class="btn authoring-dismiss">Dismiss</button>' +
        '</div>' +
        '<p class="panel-note">This is now an <strong>Obsidian household</strong>. ' +
          'Every page you see here &mdash; entities, chronicles, chronicle ' +
          'links, the works &mdash; is a plain markdown file under ' +
          '<code>campaigns/' + S.esc(S.state.campaign || '') + '/lore/</code>. ' +
          'Write in Obsidian; the studio picks it up on reload.</p>' +
        '<div class="form-block">' +
          '<div class="inline-form">' +
            '<code class="lore-path">campaigns/' + S.esc(S.state.campaign || '') +
              '/lore/</code>' +
            // disabled until the resolved ABSOLUTE path arrives: copying
            // early would hand out the relative prefix the note below
            // promises not to (ticket 16)
            '<button type="button" class="btn lore-copy" disabled ' +
              'title="Resolving the folder path\u2026">Copy path</button>' +
            '<a class="btn btn-primary lore-open hidden" ' +
              'rel="noopener">Open in Obsidian</a>' +
            '<a class="btn lore-get" target="_blank" rel="noopener" ' +
              'href="https://obsidian.md/download">Get Obsidian</a>' +
          '</div>' +
          '<p class="muted form-note">The copy button gives the full folder ' +
            'path &mdash; point any editor at it.</p>' +
          '<div class="lore-walkthrough">' +
            '<p class="muted form-note">A folder Obsidian has never seen has ' +
              'no vault to focus: the first click on Open shows ' +
              'Obsidian&rsquo;s own &ldquo;Vault not found&rdquo; error, not an ' +
              'add-vault dialog. Register the folder once &mdash; with the ' +
              'button below, or by hand in Obsidian (&ldquo;Open folder as ' +
              'vault&rdquo; &rarr; the path the Copy button gives). After that ' +
              'one-time registration, Open works.</p>' +
            '<div class="inline-form">' +
              '<button type="button" class="btn btn-primary lore-register">' +
                'Register this folder as a vault</button>' +
            '</div>' +
          '</div>' +
          '<p class="muted form-note lore-registered-note hidden">Registered. ' +
            'If Obsidian is open right now, quit and reopen it once &mdash; it ' +
            'keeps its vault list in memory and would drop this entry ' +
            'otherwise. Then Open focuses the vault.</p>' +
          '<div class="form-error"></div>' +
        '</div>' +
      '</section>'
    );
    const pathEl = card.querySelector('.lore-path');
    const openLink = card.querySelector('.lore-open');
    const copyBtn = card.querySelector('.lore-copy');
    const errBox = card.querySelector('.form-error');
    // the walkthrough shows until the folder is a registered vault (or the
    // button registers it); the registered note explains the one caveat
    const walkthrough = card.querySelector('.lore-walkthrough');
    const regNote = card.querySelector('.lore-registered-note');

    card.querySelector('.authoring-dismiss').addEventListener('click', () => {
      try { localStorage.setItem(authoringKey(S.state.campaign), '1'); }
      catch (_) {}
      card.remove();
    });

    copyBtn.addEventListener('click', async () => {
      const text = pathEl.textContent || '';
      try {
        await navigator.clipboard.writeText(text);
        S.toast('Lore folder path copied.', 'ok');
      } catch (_) {
        S.toast('Copy failed — select the path and copy it by hand.', 'error');
      }
    });

    // one click instead of Obsidian's "Open folder as vault" dance: the
    // studio merges the entry into obsidian.json (backed up first). A
    // running Obsidian keeps its vault list in memory — hence the note.
    card.querySelector('.lore-register').addEventListener('click', async () => {
      const regBtn = card.querySelector('.lore-register');
      regBtn.disabled = true;
      errBox.innerHTML = '';
      try {
        await S.api(S.campUrl('/lore/obsidian'), { method: 'POST', body: {} });
        walkthrough.classList.add('hidden');
        regNote.classList.remove('hidden');
        S.toast('Registered — if Obsidian is open right now, quit and reopen it once.', 'ok');
      } catch (err) {
        errBox.innerHTML = '';
        errBox.appendChild(S.errorPanel(err,
          'Obsidian could not be registered automatically — the note above ' +
          'still registers it by hand.'));
        regBtn.disabled = false;
      }
    });

    // the absolute folder + its obsidian:// URI are server-resolved — the
    // browser only knows the campaign name
    S.api(S.campUrl('/lore/path')).then((p) => {
      if (!card.isConnected) return;
      if (p && p.path) {
        pathEl.textContent = String(p.path);
        // the note promises the FULL folder path: enable copying only
        // once that is what the element actually holds
        copyBtn.disabled = false;
        copyBtn.removeAttribute('title');
      }
      if (p && typeof p.obsidian_uri === 'string' && /^obsidian:\/\//i.test(p.obsidian_uri)) {
        openLink.href = p.obsidian_uri; // property set: never parsed as markup
        openLink.classList.remove('hidden');
      }
      if (p && p.obsidian_registered) {
        // already one of Obsidian's vaults: Open just works — calm the card
        walkthrough.classList.add('hidden');
      }
    }).catch((err) => {
      if (!card.isConnected) return;
      copyBtn.disabled = true;
      copyBtn.title = 'The full path could not be resolved';
      errBox.innerHTML = '';
      errBox.appendChild(S.errorPanel(err,
        'The resolved folder path could not be loaded — the relative ' +
        'path shown above still holds under the studio checkout.'));
    });
    return card;
  }

  /* ----- table setup: the bundled avtt companion behind one button
     (ticket 53). The studio spawns the companion's presets publisher and
     shows its stdout verbatim — every companion behavior (the system:
     gate, the Atlas pin-mismatch policy) stays companion-side; this card
     is the button, the status line, and the refusal text. ATLAS.md is
     the always-true manual twin of everything here. */

  function tableCard() {
    const card = S.el(
      '<section class="panel panel-card table-setup-card">' +
        '<h3 class="panel-title">Table setup (Atlas VTT)</h3>' +
        '<p class="panel-note">Run the campaign at the table: the battlemaps ' +
          'you generate run as-is in <a href="https://github.com/atlas-vtt/atlas-vtt" target="_blank" rel="noopener">Atlas VTT</a>, ' +
          'and the session&rsquo;s story comes home through the Review queue. ' +
          '<a href="/atlas" target="_blank" rel="noopener">ATLAS.md</a> is the full walkthrough &mdash; every ' +
          'step here has its manual twin there.</p>' +
        '<div class="form-block">' +
          '<p class="muted form-note table-status">Checking the table setup&hellip;</p>' +
          '<div class="inline-form">' +
            '<button type="button" class="btn btn-primary table-publish" disabled ' +
              'title="Checking the companion&hellip;">Install the ICRPG preset</button>' +
          '</div>' +
          '<div class="inline-form">' +
            '<select class="table-site" aria-label="Site battlemap"></select>' +
            '<button type="button" class="btn table-publish-scenes" disabled ' +
              'title="Checking the companion&hellip;">Publish site scene</button>' +
          '</div>' +
          '<pre class="table-output hidden"></pre>' +
          '<div class="form-error"></div>' +
          '<p class="muted form-note">The vault Atlas wants is the campaign ' +
            'folder itself (ATLAS.md Step 2). The &ldquo;Register this folder as ' +
            'a vault&rdquo; button in the Authoring lore card registers the ' +
            'lore subfolder only &mdash; that one is for the lore deep-link.</p>' +
        '</div>' +
      '</section>'
    );
    const statusEl = card.querySelector('.table-status');
    const publishBtn = card.querySelector('.table-publish');
    const scenesBtn = card.querySelector('.table-publish-scenes');
    const siteSel = card.querySelector('.table-site');
    const outEl = card.querySelector('.table-output');
    const errBox = card.querySelector('.form-error');
    let companionFound = null; // null = the status call is still in flight

    // the scene button needs BOTH answers — the companion is here and a
    // site exists to publish — so it stays disabled until both land
    function syncScenesBtn() {
      if (companionFound === null) return;
      const hasSite = siteSel.options.length > 0 && !!siteSel.value;
      scenesBtn.disabled = !(companionFound && hasSite);
      scenesBtn.title = !companionFound
        ? 'The companion is not bundled with this copy'
        : (hasSite ? ''
          : 'No site battlemaps yet \u2014 generate one from a place '
            + '(ATLAS.md Step 4; cities have none)');
    }

    function statusLine(st) {
      const lines = [];
      if (!st.companion_found) {
        lines.push('This copy of the studio does not carry the preset ' +
          'companion &mdash; the manual steps in ATLAS.md are the ' +
          'always-true path.');
      }
      lines.push(st.atlas_plugin
        ? '&#10003; Atlas VTT is installed in this vault.'
        : 'Atlas VTT is not in this vault yet: in Obsidian, Settings &rarr; ' +
          'Community plugins &rarr; Browse &rarr; &ldquo;Atlas VTT&rdquo; &rarr; ' +
          'Install &rarr; Enable (ATLAS.md Step 1).');
      return lines.join(' ');
    }

    S.api(S.campUrl('/table-setup/status')).then((st) => {
      if (!card.isConnected) return;
      statusEl.innerHTML = statusLine(st);
      companionFound = !!st.companion_found;
      publishBtn.disabled = !companionFound;
      publishBtn.title = companionFound
        ? '' : 'The companion is not bundled with this copy';
      syncScenesBtn();
    }).catch((err) => {
      if (!card.isConnected) return;
      statusEl.textContent = 'The table-setup status could not be loaded.';
      errBox.innerHTML = '';
      errBox.appendChild(S.errorPanel(err));
    });

    // the picker lists the campaign's site battlemaps — the same set the
    // Maps tab shows; cities carry no .uvtt (sites only)
    S.api(S.campUrl('/maps')).then((doc) => {
      if (!card.isConnected) return;
      const sites = (doc && Array.isArray(doc.sites)) ? doc.sites : [];
      siteSel.innerHTML = '';
      sites.forEach((s) => {
        const label = (s.label && s.label !== s.slug)
          ? s.label + ' (' + s.slug + ')' : s.slug;
        siteSel.appendChild(S.el('<option value="' + S.esc(s.slug) + '">'
          + S.esc(label) + '</option>'));
      });
      if (!sites.length) {
        siteSel.appendChild(S.el('<option value=""></option>'));
        siteSel.options[0].textContent = 'no site battlemaps yet';
      }
      syncScenesBtn();
    }).catch(() => {
      // a maps listing that will not load keeps the button off with a
      // say-nothing option; the Maps tab's own error surface explains
      if (!card.isConnected) return;
      siteSel.innerHTML = '';
      siteSel.appendChild(S.el('<option value=""></option>'));
      siteSel.options[0].textContent = 'sites unavailable';
      syncScenesBtn();
    });

    publishBtn.addEventListener('click', async () => {
      publishBtn.disabled = true;
      errBox.innerHTML = '';
      outEl.classList.add('hidden');
      try {
        const res = await S.api(S.campUrl('/table-setup/publish-presets'),
                                { method: 'POST', body: {} });
        outEl.textContent = (res.stdout || '') + (res.stderr || '');
        outEl.classList.remove('hidden');
        if (res.ok) {
          S.toast('Preset installed into the campaign\u2019s atlas-vtt/.', 'ok');
          const st = await S.api(S.campUrl('/table-setup/status'));
          if (card.isConnected) statusEl.innerHTML = statusLine(st);
        } else {
          // the publisher refused (system: mismatch etc.) — its text is the answer
          S.toast('The publisher refused — see its output below.', 'error');
        }
      } catch (err) {
        errBox.innerHTML = '';
        errBox.appendChild(S.errorPanel(err,
          'The preset could not be installed \u2014 ATLAS.md\u2019s manual ' +
          'steps still work.'));
      } finally {
        publishBtn.disabled = false;
      }
    });

    scenesBtn.addEventListener('click', async () => {
      scenesBtn.disabled = true;
      publishBtn.disabled = true;
      errBox.innerHTML = '';
      outEl.classList.add('hidden');
      const site = siteSel.value || null;
      try {
        const res = await S.api(S.campUrl('/table-setup/publish-scenes'),
                                { method: 'POST',
                                  body: site ? { site: site } : {} });
        outEl.textContent = (res.stdout || '') + (res.stderr || '');
        outEl.classList.remove('hidden');
        if (res.ok) {
          // the pin-mismatch degrade stages into atlas-vtt/_inbox/ and says
          // so in the output — the designed behavior, not an error
          S.toast((res.stdout || '').indexOf('_inbox') !== -1
            ? 'Staged in atlas-vtt/_inbox/ \u2014 drag it into Atlas by hand.'
            : 'Scene published into the campaign\u2019s atlas-vtt/.', 'ok');
        } else {
          // the publisher refused — its text is the answer
          S.toast('The publisher refused — see its output below.', 'error');
        }
      } catch (err) {
        errBox.innerHTML = '';
        errBox.appendChild(S.errorPanel(err,
          'The scene could not be published \u2014 ATLAS.md\u2019s manual ' +
          'steps still work.'));
      } finally {
        scenesBtn.disabled = false;
        publishBtn.disabled = !companionFound;
      }
    });
    return card;
  }

  /* ----- quests: first-class entities on lore pages (ticket 06) -----
     A quest IS a lore page (kind: quest frontmatter); this card only
     reads it — grouping, due flags, overdue rows — and opens the same
     lore-page view the entities table uses. No new tab, no editor. */

  const QUEST_STATUSES = ['hooked', 'active', 'resolved', 'abandoned'];

  function questDueLabel(q) {
    if (q.due_week != null) return 'due week ' + q.due_week;
    if (q.due_date) return 'due ' + q.due_date;
    return '';
  }

  function questsCard(host) {
    const panel = S.el(
      '<section class="panel"><h3 class="panel-title">Quests</h3>' +
        '<div class="panel-body"><div class="loading">Loading quests…</div></div>' +
      '</section>'
    );
    const body = panel.querySelector('.panel-body');
    S.api(S.campUrl('/quests')).then((doc) => {
      body.innerHTML = '';
      const quests = (doc && Array.isArray(doc.quests)) ? doc.quests : [];
      // findings render FIRST, empty campaign or not: the panel must never
      // answer "you have no quests" while an error finding explains that a
      // bad page hid them (ticket 09)
      (Array.isArray(doc.findings) ? doc.findings : []).forEach((f) => {
        body.appendChild(S.el(
          '<p class="muted form-note">&#9888; ' + S.esc(f.message) + '</p>'));
      });
      if (!quests.length) {
        // empty state: the frontmatter contract in three lines, and the
        // way back to ticket 04's Obsidian (authoring lore) card
        const empty = S.el(
          '<div class="empty-state quests-empty">' +
            '<p>A quest is a lore page: create <code>lore/entities/&lt;name&gt;.md</code> in Obsidian with <code>kind: quest</code> in the frontmatter.</p>' +
            '<p><code>status:</code> is hooked | active | resolved | abandoned (default hooked); optional <code>given_by:</code>, <code>places:</code>, <code>factions:</code>, and a <code>due:</code> timer (a week number or an ISO date).</p>' +
            '<p>Everything except the kind is optional, extra keys are ignored, and an unknown status reads as hooked.</p>' +
          '</div>'
        );
        const obs = S.el('<button type="button" class="btn quests-obsidian">Show the Obsidian card</button>');
        obs.addEventListener('click', () => {
          try {
            localStorage.removeItem('campaign-studio.authoring-dismissed.' + S.state.campaign);
          } catch (_) {}
          S.showTab('world'); // re-render: the authoring card reflects the cleared flag
        });
        empty.appendChild(obs);
        body.appendChild(empty);
        return;
      }
      const groups = S.el('<div></div>');
      QUEST_STATUSES.forEach((status) => {
        const group = quests.filter((q) => q.status === status);
        if (!group.length) return;
        groups.appendChild(S.el(
          '<h4 class="sub-title">' + S.esc(status) +
            ' <span class="muted">(' + group.length + ')</span></h4>'));
        const list = S.el('<ul class="quest-list"></ul>');
        group.forEach((q) => {
          const due = questDueLabel(q);
          const li = S.el(
            '<li class="quest-row' + (q.overdue ? ' quest-overdue' : '') +
              '" tabindex="0" role="button" title="Open page">' +
              '<strong class="quest-name">' + S.esc(q.name || q.page) + '</strong>' +
              (q.given_by ? '<span class="pill">by ' + S.esc(q.given_by) + '</span>' : '') +
              (due ? '<span class="pill pill-when">' + S.esc(due) + '</span>' : '') +
              (q.overdue ? '<span class="pill pill-overdue">OVERDUE</span>' : '') +
              ((q.places && q.places.length)
                ? '<span class="muted quest-where">' + S.esc(q.places.join(', ')) + '</span>'
                : '') +
            '</li>'
          );
          // the existing lore-page view: the stem is the URL piece
          const openQuest = () => openEntityPage(q.page, body);
          li.addEventListener('click', openQuest);
          li.addEventListener('keydown', (ev) => {
            if (ev.key === 'Enter' || ev.key === ' ') {
              if (typeof ev.preventDefault === 'function') ev.preventDefault();
              openQuest();
            }
          });
          list.appendChild(li);
        });
        groups.appendChild(list);
      });
      body.appendChild(groups);
      body.appendChild(S.el('<div class="entity-page-host"></div>'));
    }).catch((err) => {
      body.innerHTML = '';
      body.appendChild(S.errorPanel(err, 'The quest list could not be loaded.'));
    });
    host.appendChild(panel);
  }

  /* ----- tab renderer ----- */

  S.tabs.world = async function (container) {
    container.innerHTML = '';
    if (!S.state.campaign) {
      container.appendChild(S.noCampaign());
      return;
    }

    const root = S.el('<div class="tab-root"></div>');
    container.appendChild(root);

    // The permanent 🔗: dismissal hides the card, never the way back in.
    const head = S.el(
      '<div class="world-head">' +
        '<button type="button" class="btn world-authoring-link" ' +
          'aria-label="Authoring lore" ' +
          'title="Authoring lore — where the files live">🔗</button>' +
      '</div>'
    );
    head.querySelector('.world-authoring-link').addEventListener('click', () => {
      try { localStorage.removeItem(authoringKey(S.state.campaign)); }
      catch (_) {}
      S.showTab('world'); // re-render: the card reflects the cleared flag
    });
    root.appendChild(head);
    if (!authoringDismissed(S.state.campaign)) root.appendChild(authoringCard());
    root.appendChild(tableCard());

    // Geography digest.
    const geoPanel = S.el(
      '<section class="panel"><h3 class="panel-title">Geography digest</h3>' +
        '<div class="panel-body"><div class="loading">Loading geography…</div></div></section>'
    );
    const geoBody = geoPanel.querySelector('.panel-body');
    root.appendChild(geoPanel);

    // Timeline.
    const timelinePanel = S.el(
      '<section class="panel"><h3 class="panel-title">Timeline</h3>' +
        '<div class="panel-body"><div class="loading">Loading lore…</div></div></section>'
    );
    const timelineBody = timelinePanel.querySelector('.panel-body');
    root.appendChild(timelinePanel);

    // Entities.
    const entitiesPanel = S.el(
      '<section class="panel"><h3 class="panel-title">Entities</h3>' +
        '<div class="panel-body"><div class="loading">Loading entities…</div></div></section>'
    );
    const entitiesBody = entitiesPanel.querySelector('.panel-body');
    root.appendChild(entitiesPanel);

    // Quests (kind: quest lore pages — grouped by status, overdue loud).
    questsCard(root);

    // Style panel.
    const styleHost = S.el(
      '<section class="panel"><h3 class="panel-title">Style &amp; voice</h3>' +
        '<div class="panel-body"><div class="loading">Loading style files…</div></div></section>'
    );
    const styleBody = styleHost.querySelector('.panel-body');
    root.appendChild(styleHost);

    // Generation row.
    const genRow = S.el('<div class="digest-grid"></div>');
    root.appendChild(genRow);
    backstoryCard(genRow);
    nameHelperCard(genRow);
    missingPagesCard(genRow);

    // Geography is optional-ish for this tab; lore is the core. Load both,
    // each failing into its own panel so one broken route doesn't kill the tab.
    S.api(S.campUrl('/geography')).then((geo) => {
      geographyDigest(geo, geoBody);
    }).catch((err) => {
      geoBody.innerHTML = '';
      if (err && err.status === 404) {
        geoBody.appendChild(S.emptyState('No geography yet — generate a world on the Maps tab.'));
        return;
      }
      geoBody.appendChild(S.errorPanel(err, 'World geography could not be loaded.'));
    });

    try {
      const lore = await S.api(S.campUrl('/lore'));
      const timeline = (lore && Array.isArray(lore.timeline)) ? lore.timeline.slice() : [];
      timeline.sort((a, b) => String(a.id || '').localeCompare(String(b.id || '')));
      timelineList(timeline, timelineBody);
      entitiesTable(normalizeEntities(lore && lore.entities), entitiesBody);
      stylePanel(lore && lore.style, styleBody);
    } catch (err) {
      timelineBody.innerHTML = '';
      timelineBody.appendChild(S.errorPanel(err, 'The lore store could not be loaded.'));
      entitiesBody.innerHTML = '';
      entitiesBody.appendChild(S.errorPanel(err));
      styleBody.innerHTML = '';
      styleBody.appendChild(S.errorPanel(err));
    }
  };
}());
