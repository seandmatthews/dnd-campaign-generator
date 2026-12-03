# 88 — Fix `verification/check.py` real Vale integration, `--discriminate` CLI crash, and LLM/prose checks

**Status:** completed (2026-12-02)
**Priority:** P1 — `vale_findings()` crashes on real Vale JSON and `Regression.yml` is inert; `--discriminate` crashes 100% of the time; `[truncated]` breaks LLM JSON parsing
**Area:** `verification/check.py`, `verification/.vale.ini`, `verification/styles/Tabletop/Regression.yml`, `verification/prompts/specificity.md`, `verification/tests/test_check.py`
**Found by:** adversarial review 2026-12-02

## Problem

1. **Real Vale integration is completely broken (`verification/check.py:243-267`, `verification/.vale.ini:1-4`, `verification/styles/Tabletop/Regression.yml:6`):**
   - Real `vale --output JSON` emits `{ "<filepath>": [ {alert}, ... ] }` — a JSON **list** of alerts per file, not a nested dict. Line 260 (`for _block, alerts in blocks.items():`) crashes with `AttributeError: 'list' object has no attribute 'items'` on any real Vale run with findings (`test_check.py:147` mocked a fictional dict-of-dicts shape).
   - Line 264 reads `a.get("Level", "suggestion")` instead of Vale's actual `"Severity"` key, silently downgrading all Vale `error`/`warning` findings to `suggestion`.
   - `verification/.vale.ini` defines `BasedOnStyles = Tabletop` without `StylesPath = styles`, so Vale cannot locate `verification/styles/Tabletop/`.
   - `Regression.yml:6` uses `words:` under `extends: existence` instead of Vale's required `tokens:` key (as in `NotJustBut.yml:6`), making the fantasy-slop ban list broken/inert.
   - Line 252 runs `subprocess.run(..., text=True)` without `encoding="utf-8", errors="replace"`, crashing on Windows `cp1252` when `EmDash.yml`'s message contains `—`, and empty `paths` invokes `vale` with no file args.
2. **`--discriminate` CLI is 100% unusable (`verification/check.py:562, 591, 613, 617, 634-635`):**
   - Line 613 requires positional `paths` (`nargs="+"`), so running the documented `python check.py --discriminate canon.md decoy1.md decoy2.md` fails argparse immediately.
   - Even with a dummy positional arg, line 635 calls `discriminate(state_text, *args.discriminate)`, passing **4** positional arguments to `def discriminate(state_text, canon_path, decoy_paths):` (which takes **3**), crashing 100% of the time with `TypeError`.
   - `discriminate()` also does not check file existence, does not catch `_complete()` exceptions, and line 591 crashes on non-string elements in `cues_raw`.
3. **LLM JSON extraction, prompt injection, schema validation, and structural prose bugs (`verification/check.py:177, 191-205, 480-547, 568-573`, `verification/prompts/specificity.md:17`):**
   - When `_complete()` hits `max_budget`, it appends `"\n\n[truncated]"`. `llm_findings()` then runs greedy `re.search(r"\[.*\]|\{.*\}", raw, re.DOTALL)`, which captures through the `]` of `[truncated]` and guarantees `json.loads()` fails. Non-dict elements in the parsed array crash `_decorate()`.
   - Chained `.replace()` in prompt rendering (`lines 491, 568-573`) cross-contaminates if `state_text` or `TEXT_A` contains `{{TEXT}}` / `{{TEXT_B}}`.
   - `validate()` (`lines 538-547`) does not enforce `findings.schema.json`'s `additionalProperties: false` or `line: {type: integer, minimum: 1}` (and `specificity.md:17` tells the LLM to emit `"rewrite"`, violating `additionalProperties: false`); non-string `quote` crashes `_decorate()` line 513 (`text.find(quote)` → `TypeError`).
   - Line 177: when `text.find(s)` returns `-1`, `text[:-1].count("\n") + 1` falsely reports the **last line of the file**. `adverb-fog` scans raw frontmatter/URLs/code blocks, and `epigram-cadence` counts headings/lists/statblocks in `len(paras)`.

## Proposal

1. Fix Vale integration:
   - Parse both Vale's real `{filepath: [alerts]}` list shape (and gracefully tolerate empty/legacy shapes), read `a.get("Severity") or a.get("Level") or "suggestion"`, pass `encoding="utf-8", errors="replace"` to `subprocess.run`, and short-circuit on empty `paths`.
   - Add `StylesPath = styles` to `verification/.vale.ini` and change `words:` → `tokens:` in `verification/styles/Tabletop/Regression.yml`.
   - Update `test_check.py`'s Vale mock to real Vale JSON (`{filepath: [alerts]}` with `"Severity"`).
2. Fix `--discriminate`:
   - Make positional `paths` `nargs="*"` (requiring non-empty `paths` only when `--discriminate` is not set).
   - Call `discriminate(state_text, args.discriminate[0], args.discriminate[1:])`; guard missing files, LLM errors, and stringify `cues_raw` items safely.
3. Harden LLM parsing, validation, and prose checks:
   - Strip trailing `[truncated]` marker before JSON extraction and extract balanced JSON via `json.JSONDecoder().raw_decode()`; skip non-dict items cleanly.
   - Use single-pass regex substitution for prompt placeholders.
   - Enforce `findings.schema.json` types (`isinstance(line, int) and not isinstance(line, bool) and line >= 1`, string `quote`, allowed keys matching `additionalProperties: false` — either add optional `rewrite` to schema or strip extra keys / align `specificity.md`).
   - Guard `idx = text.find(s)` when `idx == -1` (fallback to line `1` or search cleaned first sentence); strip frontmatter/fenced code blocks before `adverb-fog` and exclude non-prose blocks from `epigram-cadence`'s denominator.

## Acceptance criteria

- [x] `vale_findings()` parses real Vale JSON (`{filepath: [{"Severity": "warning", "Check": ..., "Line": ..., "Match": ..., "Message": ...}]}`) and preserves `Severity`, `.vale.ini` sets `StylesPath = styles`, and `Regression.yml` uses `tokens:` — pinned by `verification/tests/test_check.py`
- [x] Running `python verification/check.py --discriminate canon.md d1.md d2.md` succeeds without requiring extra `paths` and without `TypeError` — pinned by `verification/tests/test_check.py`
- [x] `llm_findings()` cleanly parses valid JSON even when `_complete()` appends `\n\n[truncated]`, avoids placeholder cross-contamination, and `validate()` enforces `line >= 1` integer and allowed schema keys — pinned by `verification/tests/test_check.py`
- [x] `adverb-fog` ignores YAML frontmatter and code fences, and missing sentence substrings never report the last line of the file — pinned by `verification/tests/test_check.py`

## Implementation notes (2026-12-02)

- `verification/.vale.ini`: added `StylesPath = styles`.
- `verification/styles/Tabletop/Regression.yml`: changed `words:` to `tokens:`.
- `verification/check.py`:
  - Fixed `vale_findings()` to short-circuit on empty `paths`, pass `encoding="utf-8", errors="replace"`, parse real Vale JSON `{filepath: [alerts]}` (while also tolerating nested dict shapes), and read `Severity` (falling back to `Level`).
  - Fixed `main()` to accept `paths` with `nargs="*"` (requiring non-empty `paths` only when `--discriminate` is unset) and call `discriminate(state_text, args.discriminate[0], args.discriminate[1:])`; hardened `discriminate()` for missing files, `_complete()` errors, and non-string `cues`.
  - Added single-pass `_render_prompt()`, balanced `_extract_json()` (stripping trailing `[truncated]` markers), non-dict filtering in `llm_findings()`, strict `_decorate()` (stringifying `quote`/`note`, folding optional `rewrite` into `note`, emitting only schema-allowed keys), and full `findings.schema.json` `items` validation (`required`, `additionalProperties: false`, integer `line >= 1`, string fields).
  - Added `_strip_non_prose()` and `_locate_line()` so `adverb-fog` ignores frontmatter/code fences/URLs, `epigram-cadence` uses prose paragraphs as its denominator, and missing sentence substrings never report the last line of the file.
- Verified with `verification/tests/test_check.py` and `studio/tests/test_statblock_fence.py` (13 passed).
