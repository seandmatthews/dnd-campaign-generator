"""Zero-dependency tests for the verification ladder's structural layer.

Run directly:  python tests/test_check.py
"""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import check

FAILED = []


def ok(name, cond, detail=""):
    print(f"  {name}: {'OK' if cond else 'FAIL ' + detail}")
    if not cond:
        FAILED.append(name)


# --- long sentences -------------------------------------------------------
text = "This is fine. " + ("word " * 40).strip() + ". Short one."
f = check.structural_findings(pathlib.Path("x.md"), text)
ok("long sentence flagged", any(x["rule"] == "structural/long-sentence" for x in f))
ok("clean text has no long-sentence finding",
   not any(x["rule"] == "structural/long-sentence"
           for x in check.structural_findings(pathlib.Path("x.md"), "Short. Also short. Fine.")))

# --- uniform rhythm -------------------------------------------------------
uniform = " ".join(f"Word{ i } verb object today." for i in range(12))
varied = ("The Mint opened its coffers and found, famously, the bottom of them. "
          "Sera walked. The harbor, picketed shut since the strike began, stayed shut; "
          "the customs men went home. A long paragraph of a sentence followed, piling clause "
          "upon clause, dragging through the Tanneries and out the other side, past the "
          "rendering pits where the gang hauled hides for coppers, until it stopped. "
          "Silence. Then the bells rang.")
ok("uniform rhythm flagged", any(x["rule"] == "structural/uniform-rhythm"
                                 for x in check.structural_findings(pathlib.Path("x.md"), uniform)))
ok("varied rhythm passes", not any(x["rule"] == "structural/uniform-rhythm"
                                   for x in check.structural_findings(pathlib.Path("x.md"), varied)))

# --- adverb fog -----------------------------------------------------------
foggy = "Suddenly, quietly, deliberately, carefully, slowly, surely, the gang moved."
ok("adverb fog flagged", any(x["rule"] == "structural/adverb-fog"
                             for x in check.structural_findings(pathlib.Path("x.md"), foggy)))
ok("'family' and 'only' not counted as adverbs",
   not any(x["rule"] == "structural/adverb-fog"
           for x in check.structural_findings(pathlib.Path("x.md"),
                                              "The family only watched. A holy day, an early bell, an ally.")))

# --- epigram cadence ------------------------------------------------------
punchy = "\n\n".join(
    f"Paragraph {i} wanders through some ordinary business of the week and arrives "
    "at its business's natural end, resolving nothing much in particular at length. "
    "So it went." for i in range(7))
flat = "\n\n".join(
    f"Paragraph {i} reports the week's ordinary business in moderate clauses that end "
    "without any performance whatsoever, closing on a plain participial phrase, "
    "settle accounts being the work of the dockside office." for i in range(7))
ok("epigram cadence flagged", any(x["rule"] == "structural/epigram-cadence"
                                  for x in check.structural_findings(pathlib.Path("x.md"), punchy)))
ok("flat cadence passes", not any(x["rule"] == "structural/epigram-cadence"
                                  for x in check.structural_findings(pathlib.Path("x.md"), flat)))

# --- canon variants -------------------------------------------------------
canon_text = ("Ruravaqan held. Ruravaquan did not exist. The Ruravaqan's harbor stayed shut, "
              "and Sera of Ruravaqan waited.")
hits = check.canon_variants(canon_text, ["Ruravaqan", "Sera"])
flagged = {v for _, _, v in hits}
ok("typo variant flagged", "Ruravaquan" in flagged, str(flagged))
ok("possessive of exact term not flagged", "Ruravaqan's" not in flagged)
ok("exact term not flagged", "Ruravaqan" not in flagged and "Sera" not in flagged)

# --- multi-word canon terms (once inert) -----------------------------------
multi_hits = check.canon_variants("The Reliquarry fell. The Dockes stayed shut.",
                                  ["the Reliquary", "the Docks"])
multi_flagged = {v for _, _, v in multi_hits}
multi_terms = {t for _, t, _ in multi_hits}
ok("multi-word term typo flagged (Reliquarry)", "the Reliquary" in multi_terms,
   str(multi_hits))
ok("multi-word term typo flagged (Dockes)", "the Docks" in multi_terms,
   str(multi_hits))
ok("the variants themselves are the tokens", {"Reliquarry", "Dockes"} == multi_flagged)
ok("exact multi-word member word not flagged",
   not check.canon_variants("The Reliquary itself stood.", ["the Reliquary"]))

# --- sentences(): frontmatter and lists are not prose ----------------------
doc = ("---\ntitle: week one\npunctuation: none\n---\n\n"
       "# Week one\n\n- fog rolls in\n- the strike holds\n- no coin moves\n\n"
       "The Mint opened its coffers and found the bottom of them. Silence fell.")
sf = check.structural_findings(pathlib.Path("x.md"), doc)
ok("frontmatter/bullets produce no long-sentence false positive",
   not any(x["rule"] == "structural/long-sentence" for x in sf), str(sf))
ok("the real prose sentence still counts",
   len(check.sentences(doc)) == 2, str(check.sentences(doc)))

# --- LLM finding decoration: model shape -> schema shape -------------------
model_finding = {"rule": "canon-audit", "quote": "The Mint opened its coffers",
                 "note": "STATE does not back it", "severity": "error"}
decorated = check._decorate(model_finding, pathlib.Path("canon-audit.md"),
                            "intro line\nThe Mint opened its coffers and found the bottom.",
                            pathlib.Path("chronicle/0001.md"))
ok("decorated finding passes validate", check.validate(decorated)[0], str(decorated))
ok("decoration locates the quote's line", decorated["line"] == 2, str(decorated["line"]))
ok("decoration attributes the audited file", decorated["file"] == str(pathlib.Path("chronicle/0001.md")))
ok("severity maps to level", decorated["level"] == "error")
bad_sev = check._decorate(dict(model_finding, severity="catastrophic"),
                          pathlib.Path("canon-audit.md"), "text", None)
ok("unknown severity folds to suggestion", bad_sev["level"] == "suggestion"
   and check.validate(bad_sev)[0])

# --- encoding resilience ----------------------------------------------------
# The regression: one cp1252-resaved file aborted the whole run — no
# findings.json at all, even for the good files in the same batch.
import tempfile as _tmp
import json as _json
with _tmp.TemporaryDirectory() as td:
    tdir = pathlib.Path(td)
    bad = tdir / "resaved.md"
    bad.write_bytes("The doge\u2019s ledger — cp1252 bytes.".encode("cp1252"))
    good = tdir / "clean.md"
    good.write_text("Short. Also short. Fine.", encoding="utf-8")

    ok("read_text degrades on non-UTF-8", check.read_text(bad) is None)
    ok("read_text passes on UTF-8", check.read_text(good) is not None)

    out = tdir / "findings"
    rc = check.main([str(tdir), "--out", str(out)])
    ok("one bad file no longer kills the run", rc == 0 and (out / "findings.json").is_file())
    if (out / "findings.json").is_file():
        all_findings = _json.loads((out / "findings.json").read_text(encoding="utf-8"))
        enc = [x for x in all_findings if x["rule"] == "prose/encoding"
               and "resaved.md" in x["file"]]
        ok("encoding finding names the bad file", len(enc) == 1, str(all_findings)[:200])
        ok("clean file still checked",
           not any("clean.md" in x["file"] and x["rule"] == "prose/encoding"
                   for x in all_findings))
    ok("encoding finding passes validate", check.validate(check.encoding_finding(bad))[0])

# --- the schema file is the contract ---------------------------------------
ok("required keys loaded from findings.schema.json",
   check._schema_required() == {"file", "line", "rule", "level", "quote"},
   str(check._schema_required()))

# --- vale alert key: real Vale JSON shape + Check/Rule + Severity ----------
import subprocess as _sp
vale_json = '{"file.md": [{"Line": 4, "Check": "Tabletop.Regression", "Severity": "warning", "Match": "ancient evil", "Message": "no \u2014 say what this world calls it"}]}'
saved_which, saved_run = check.shutil.which, check.subprocess.run
check.shutil.which = lambda name: "/fake/vale"
vale_run_kwargs = {}
def _fake_vale_run(*a, **k):
    vale_run_kwargs.clear()
    vale_run_kwargs.update(k)
    return _sp.CompletedProcess(a[0], 0, vale_json, "")
check.subprocess.run = _fake_vale_run
try:
    vfindings, ran = check.vale_findings([pathlib.Path("file.md")])
finally:
    check.shutil.which, check.subprocess.run = saved_which, saved_run
ok("vale ran in fake mode", ran)
ok("vale subprocess uses utf-8 encoding",
   vale_run_kwargs.get("encoding") == "utf-8" and vale_run_kwargs.get("errors") == "replace",
   str(vale_run_kwargs))
ok("vale rule id read from Check key",
   any(x["rule"] == "vale/Tabletop.Regression" for x in vfindings), str(vfindings))
ok("vale Severity preserved as level",
   any(x["level"] == "warning" for x in vfindings), str(vfindings))
old_json = '{"file.md": {"path": [{"Line": 4, "Rule": "Tabletop.Regression", "Level": "error", "Match": "ancient evil", "Message": "no"}]}}'
check.shutil.which = lambda name: "/fake/vale"
check.subprocess.run = lambda *a, **k: _sp.CompletedProcess(a[0], 0, old_json, "")
try:
    vfindings_old, _ = check.vale_findings([pathlib.Path("file.md")])
finally:
    check.shutil.which, check.subprocess.run = saved_which, saved_run
ok("older vale Rule key still works",
   any(x["rule"] == "vale/Tabletop.Regression" and x["level"] == "error" for x in vfindings_old),
   str(vfindings_old))
ok("vale_findings short-circuits on empty paths", check.vale_findings([]) == ([], False))
ok(".vale.ini defines StylesPath = styles",
   "StylesPath = styles" in (check.ROOT / ".vale.ini").read_text(encoding="utf-8"))
reg_yml = (check.ROOT / "styles" / "Tabletop" / "Regression.yml").read_text(encoding="utf-8")
ok("Regression.yml uses tokens: instead of words:",
   "\ntokens:" in reg_yml and "\nwords:" not in reg_yml)

# --- the styles must load in a REAL vale -----------------------------------
# Real vale (3.x) rejects an `occurrence` style that carries `count:` — E201
# "has invalid keys: 'count'", exit 2, no JSON — so the whole taste layer
# died before checking a word. Found 2026-12-20 by running vale 3.32.0
# against the shipped styles; every test above fakes the binary's output
# and could not see it.
import shutil as _sh
_styles = check.ROOT / "styles" / "Tabletop"
occurrence_with_count = [
    p.name for p in sorted(_styles.glob("*.yml"))
    if "extends: occurrence" in p.read_text(encoding="utf-8")
    and any(ln.strip().startswith("count:") for ln in p.read_text(encoding="utf-8").splitlines())]
ok("no occurrence style carries the key real vale rejects",
   not occurrence_with_count, str(occurrence_with_count))

# With the real binary on PATH the taste layer runs for real: the shipped
# styles load (no vale/error), a banned phrase comes back as a
# Tabletop.Regression error on its own line, and a cap fires. Skipped with
# a note when vale is not installed (CI has none).
if _sh.which("vale"):
    with _tmp.TemporaryDirectory() as _live_dir:
        _live = pathlib.Path(_live_dir) / "prose.md"
        _live.write_text(
            "An ancient evil stirs; nobody speaks; a hush falls; the wardens look away.\n\n"
            "The bridge is out and the ferryman wants paying.\n", encoding="utf-8")
        live, live_ran = check.vale_findings([_live])
    ok("real vale: the shipped styles load (no vale/error)",
       live_ran and not any(x["rule"] == "vale/error" for x in live), str(live)[:300])
    ok("real vale: a banned phrase is a Regression error on its line",
       any(x["rule"] == "vale/Tabletop.Regression" and x["level"] == "error" and x["line"] == 1
           for x in live), str(live))
    ok("real vale: the semicolon cap fires",
       any(x["rule"] == "vale/Tabletop.Semicolons" for x in live), str(live))
    print(f"  (real vale: {len(live)} alert(s), via {_sh.which('vale')})")
else:
    print("  real vale: SKIP (vale not on PATH - install it to run the taste layer's live check)")

# --- one cp1252-resaved page must not blank the taste layer ---------------
with _tmp.TemporaryDirectory() as _mix_dir:
    _mix = pathlib.Path(_mix_dir)
    (_mix / "resaved.md").write_bytes(
        "The doge\u2019s ledger \u2014 cp1252 bytes.".encode("cp1252"))
    (_mix / "good.md").write_text("An ancient evil stirs.\n", encoding="utf-8")
    _argv = {}
    def _capture_run(*a, **k):
        _argv.clear()
        _argv.update(args=a, kwargs=k)
        return _sp.CompletedProcess(a[0], 0, "{}", "")
    check.shutil.which, check.subprocess.run = lambda name: "/fake/vale", _capture_run
    try:
        check.vale_findings([_mix / "resaved.md", _mix / "good.md"])
    finally:
        check.shutil.which, check.subprocess.run = saved_which, saved_run
    _cmdline = _argv["args"][0]
    _passed = [pathlib.Path(x).name for x in _cmdline[_cmdline.index("JSON") + 1:]]
    ok("a page that is not UTF-8 is left out of the vale run",
       _passed == ["good.md"], str(_passed))
    if _sh.which("vale"):
        mixed, _ = check.vale_findings([_mix / "resaved.md", _mix / "good.md"])
        ok("real vale: a cp1252 page beside a good one no longer blanks the batch",
           not any(x["rule"] == "vale/error" for x in mixed)
           and any(x["rule"] == "vale/Tabletop.Regression" for x in mixed), str(mixed))

# --- statblock fences (ticket 49) -----------------------------------------
fenced = ("The ferryman watches the quay.\n\n"
          "```statblock\nhearts: 4\neffort: d6\nac: 12\n```\n")
sf = check.structural_findings(pathlib.Path("x.md"), fenced)
ok("well-formed fence draws no statblock finding",
   not any(x["rule"] == "structural/statblock-fence" for x in sf), str(sf))
bad = "Prose line.\n\n```statblock\nhearts: many\n\nshield:\nnot a pair\n```\n"
bf = [x for x in check.structural_findings(pathlib.Path("x.md"), bad)
      if x["rule"] == "structural/statblock-fence"]
ok("non-numeric value flagged", any("many" in x["note"] for x in bf), str(bf))
ok("empty value flagged", any("empty value" in x["note"] for x in bf))
ok("empty line flagged", any("empty line" in x["note"] for x in bf))
ok("non key:value line flagged", any("not a `key: value`" in x["note"] for x in bf))
ok("every statblock finding validates against the schema",
   all(check.validate(x)[0] for x in bf))


# --- findings schema ------------------------------------------------------
good = {"file": "x.md", "line": 3, "rule": "vale/Regression", "level": "error", "quote": "ancient evil"}
ok("valid finding accepted", check.validate(good)[0])
ok("finding missing keys rejected", not check.validate({"rule": "x", "quote": ""})[0])
ok("bad level rejected", not check.validate(dict(good, level="catastrophic"))[0])


# --- the third client (ticket 62): llm.env precedence, metering, guards ----
# check.py resolves its provider through the SAME precedence chain as the
# twins and meters its calls; the LLM layer runs here over a patched
# urlopen in a pinned world — no network, none of the machine's config.
import os as _os

with _tmp.TemporaryDirectory() as td:
    tdir = pathlib.Path(td)
    saved_env = {k: _os.environ.pop(k, None)
                 for k in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL",
                           "ZAI_API_KEY", "LLM_MAX_CALLS")}
    saved_env_file, saved_config = check.ENV_FILE, check._CONFIG
    saved_urlopen = check.urllib.request.urlopen
    try:
        check.ENV_FILE = tdir / "absent-llm.env"
        check._CONFIG = tdir / "absent-provider-config.json"

        cfg = check.resolve_config()
        ok("defaults are the Z.ai coding endpoint",
           cfg["url"] == check.API_URL and cfg["model"] == check.MODEL, str(cfg))
        ok("no key anywhere resolves to ''", cfg["key"] == "", str(cfg))

        envfile = tdir / "llm.env"
        envfile.write_text("LLM_BASE_URL=https://api.openai.com/v1\n"
                           "LLM_API_KEY=file-key\nLLM_MODEL=gpt-4o-mini\n",
                           encoding="utf-8")
        check.ENV_FILE = envfile
        cfg = check.resolve_config()
        ok("llm.env feeds endpoint/key/model",
           cfg["url"] == "https://api.openai.com/v1/chat/completions"
           and cfg["key"] == "file-key" and cfg["model"] == "gpt-4o-mini",
           str(cfg))

        _os.environ["LLM_API_KEY"] = "env-key"
        cfg = check.resolve_config()
        ok("environment beats llm.env", cfg["key"] == "env-key", str(cfg))
        _os.environ.pop("LLM_API_KEY", None)

        envfile.write_text("LLM_BASE_URL=https://api.openai.com/v1\n",
                           encoding="utf-8")
        try:
            check.resolve_config()
            ok("custom base without a model refuses", False, "no raise")
        except RuntimeError as e:
            ok("custom base without a model refuses", "LLM_MODEL" in str(e), str(e))

        # the legacy walk must scan rule 1 (the coding-plan key) FIRST —
        # the old order took rule 0 and could pick the wrong key
        cfgdir = tdir / ".zcode" / "v2"
        cfgdir.mkdir(parents=True)
        (cfgdir / "provider_config.json").write_text(_json.dumps({
            "config": {"providerConfigRules": {"providerRules": [
                {"config": {"access": {"apiKey": "rule-zero-key"}}},
                {"config": {"access": {"apiKey": "rule-one-key"}}},
            ]}}}), encoding="utf-8")
        check._CONFIG = cfgdir / "provider_config.json"
        check.ENV_FILE = tdir / "absent-llm.env"
        ok("legacy key scan prefers the coding-plan rule",
           check._find_key() == "rule-one-key", check._find_key())

        # metering + shape guards over a patched urlopen (no network)
        envfile.write_text("LLM_API_KEY=k\n", encoding="utf-8")
        check.ENV_FILE = envfile

        class FakeResp:
            def __init__(self, payload):
                self._payload = payload

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return _json.dumps(self._payload).encode()

        check.urllib.request.urlopen = lambda req, timeout=None: FakeResp(
            {"choices": [{"message": {"content": "x"},
                          "finish_reason": "stop"}],
             "usage": {}})
        check.begin_run(limit=1)
        ok("first metered call returns", check._complete("p") == "x")
        try:
            check._complete("second")
            ok("ceiling stops between calls", False, "no raise")
        except check.BudgetExceeded as e:
            ok("ceiling stops between calls", "ceiling" in str(e), str(e))
        ok("the spent call is metered", check.run_usage()["calls"] == 1,
           str(check.run_usage()))

        check.urllib.request.urlopen = lambda req, timeout=None: FakeResp(
            {"choices": []})
        check.begin_run(limit=5)
        try:
            check._complete("p")
            ok("no-choices 200 is a readable error", False, "no raise")
        except RuntimeError as e:
            ok("no-choices 200 is a readable error", "no choices" in str(e), str(e))

        check.urllib.request.urlopen = lambda req, timeout=None: FakeResp(
            [{"role": "assistant", "content": "hi"}])
        check.begin_run(limit=5)
        try:
            check._complete("p")
            ok("array-body 200 is a readable error", False, "no raise")
        except RuntimeError as e:
            ok("array-body 200 is a readable error",
               "no choices" in str(e) and "JSON object" in str(e), str(e))
    finally:
        check.urllib.request.urlopen = saved_urlopen
        check.ENV_FILE, check._CONFIG = saved_env_file, saved_config
        for k, v in saved_env.items():
            if v is None:
                _os.environ.pop(k, None)
            else:
                _os.environ[k] = v


print()
# --- Ticket 88: --discriminate CLI, [truncated] JSON, schema & prose fixes -
with _tmp.TemporaryDirectory() as td:
    tdir = pathlib.Path(td)
    canon_p = tdir / "canon.md"
    d1_p = tdir / "d1.md"
    d2_p = tdir / "d2.md"
    canon_p.write_text("Sera audited the Salt Quay ledger.", encoding="utf-8")
    d1_p.write_text("A mysterious figure entered the tavern.", encoding="utf-8")
    d2_p.write_text("Dark forces gathered beyond the hills.", encoding="utf-8")
    out_dir = tdir / "disc-out"

    saved_complete = check._complete
    captured_prompts = []

    def fake_complete_disc(prompt, *a, **k):
        captured_prompts.append(prompt)
        return '{"choice": "A", "confidence": 0.9, "cues": ["Salt Quay", 42]}\n\n[truncated]'

    check._complete = fake_complete_disc
    try:
        rc = check.main(["--discriminate", str(canon_p), str(d1_p), str(d2_p),
                         "--out", str(out_dir)])
    finally:
        check._complete = saved_complete
    ok("--discriminate runs without extra paths and without TypeError",
       rc == 0 and (out_dir / "findings.json").is_file())
    if (out_dir / "findings.json").is_file():
        df = _json.loads((out_dir / "findings.json").read_text(encoding="utf-8"))
        ok("--discriminate writes validated finding",
           len(df) == 1 and df[0]["level"] == "suggestion", str(df))

    # llm_findings with [truncated], placeholder injection, rewrite + non-string quote
    pf = check.PROMPTS_DIR / "specificity.md"
    captured_prompts.clear()

    def fake_complete_llm(prompt, *a, **k):
        captured_prompts.append(prompt)
        return ('[{"rule": "specificity", "quote": "Generic line.", '
                '"rewrite": "Sera signed the Salt Quay writ.", '
                '"note": "anchored", "severity": "warning"}, '
                '{"rule": "specificity", "quote": 123, "note": "num quote", "severity": "warning"}, '
                '"stray-non-dict"]\n\n[truncated]')

    check._complete = fake_complete_llm
    try:
        lf = check.llm_findings(
            pf, state_text="marker {{TEXT}} in state",
            text="Line one.\nGeneric line.\n", source_file="ch.md")
    finally:
        check._complete = saved_complete
    ok("llm_findings parses JSON despite trailing [truncated] and non-dict element",
       len(lf) == 2 and lf[0]["line"] == 2 and "rewrite:" in lf[0]["note"], str(lf))
    ok("llm_findings decorated results pass strict validate()",
       all(check.validate(x)[0] for x in lf), str(lf))
    ok("single-pass prompt rendering prevents {{TEXT}} injection via STATE",
       captured_prompts and "marker {{TEXT}} in state" in captured_prompts[0],
       captured_prompts[0][:200] if captured_prompts else "")

# strict schema validation: line >= 1 int, no bool, no extra keys
ok("validate rejects line=0", not check.validate(dict(good, line=0))[0])
ok("validate rejects line=True (bool)", not check.validate(dict(good, line=True))[0])
ok("validate rejects line='3' (str)", not check.validate(dict(good, line="3"))[0])
ok("validate rejects additionalProperties", not check.validate(dict(good, extra_key="x"))[0])

# adverb-fog ignores YAML frontmatter and code fences; missing substring never reports last line
fm_code_doc = (
    "---\n"
    "note: quickly silently suddenly deliberately carefully slowly surely\n"
    "---\n\n"
    "```yaml\n"
    "adverbs: quickly silently suddenly deliberately carefully slowly surely\n"
    "```\n\n"
    "The watch locked the iron quay gate at dusk and went home to supper.\n"
    "Line nine.\n"
    "Line ten.\n"
)
f_fm = check.structural_findings(pathlib.Path("fm.md"), fm_code_doc)
ok("adverb-fog ignores frontmatter and code fences",
   not any(x["rule"] == "structural/adverb-fog" for x in f_fm), str(f_fm))
ok("_locate_line never reports last line on missing substring",
   check._locate_line(fm_code_doc, "does not exist anywhere") == 1)

# --- Ticket 95: prompts instruct only keys the parser keeps first-class ----
# specificity.md used to ask the model for a "rewrite" key that _decorate
# folds away into note (ticket 88 kept the fold for older outputs; the
# prompt never caught up). Every key a prompt's JSON example instructs must
# be one the parser consumes as a first-class field: {rule, quote, note,
# severity} for the array prompts (the _decorate model shape). The
# discriminator prompt is exempt here — its example is pseudo-JSON
# ("confidence": 0.0-1.0) and its keys are consumed by discriminate(), a
# different path. The rewrite->note fold itself stays and is pinned above.
for pf in sorted(check.PROMPTS_DIR.glob("*.md")):
    if pf.stem == "discriminator":
        continue
    example, found = check._extract_json(pf.read_text(encoding="utf-8"))
    ok(f"{pf.stem}: example instructs only first-class _decorate keys",
       found and isinstance(example, list) and example
       and all(isinstance(item, dict)
               and set(item) <= {"rule", "quote", "note", "severity"}
               for item in example), str(example))
    decorated = check._decorate(example[0], pf, "quote text", None)
    ok(f"{pf.stem}: example decorates to a strict-schema finding",
       check.validate(decorated)[0], str(decorated))
ok("specificity.md no longer instructs the folded-away rewrite key",
   '"rewrite"' not in (check.PROMPTS_DIR / "specificity.md")
   .read_text(encoding="utf-8"))

if FAILED:
    print(f"{len(FAILED)} test(s) failed: {FAILED}")
    sys.exit(1)
print("all check.py tests passed")
