# 114 — a UTF-8 BOM costs `ingest.py` its first bullet and `check.py` its frontmatter

**Status:** proposed
**Priority:** P2 — silent data loss on files saved as "UTF-8 with BOM" (Notepad's option, Windows PowerShell 5.1's `Set-Content -Encoding UTF8`)
**Area:** `agentic-simulator/src/ingest.py`, `verification/check.py`, `agentic-simulator/tests/test_ingest.py`, `verification/tests/test_check.py`
**Found by:** the 2026-12-21 code review, re-verified against main `def5101` on 2026-12-23

## Problem

Three plain-text readers open with `encoding="utf-8"`, which keeps a
leading BOM as `\ufeff`:

- `ingest.py:238` (`main`, extract branch) —
  `notes_text = pathlib.Path(rest[0]).read_text(encoding="utf-8")`
- `check.py:77` (`read_text`) —
  `return pathlib.Path(path).read_text(encoding="utf-8")`
- `check.py:66` (`load_canon`) —
  `CANON_FILE.read_text(encoding="utf-8")`

**ingest.** `extract` matches `line.strip()` against `_BULLET`
(`ingest.py:51`, `:110`); U+FEFF is not whitespace to `str.strip()`, so
the first line never matches. Reproduced at `def5101`: notes saved as
`BOM + "- FIRST bullet: the treasury burned.\n- SECOND bullet: …"` →
`ingest.extract` returns 1 proposal, "SECOND bullet…". Without the BOM,
2. Nothing says a bullet was dropped.

**check.** `_strip_non_prose` removes frontmatter with
`re.sub(r"\A---\r?\n.*?\r?\n---\r?\n?", "", text, …)` (`check.py:92`);
`\A---` cannot match `\ufeff---`, so the frontmatter is linted as prose.
Reproduced: `BOM + "---\ntitle: The Vault\ntags: [really]\n---\n\n<one clean sentence>"`
→ `('structural/adverb-fog', '1 -ly adverbs', '5.0% of words — cap is 4%')`;
the same page without the BOM → `[]`. `check.sentences` returns one blob
beginning `\ufeff---\ntitle: …`. `load_canon` reads the lexicon the same
way; a BOM there would ride on the first term (not exercised in the
review).

The YAML readers are unaffected: PyYAML tolerates a leading BOM in a str
(`yaml.safe_load("\ufeffmeta: …")` parses), so `store.load_state` and
`ingest.read_pending` (`ingest.py:132`) need no change.

## Proposal

1. `ingest.py:238`: `read_text(encoding="utf-8-sig")` — plain UTF-8
   decodes unchanged, a BOM is eaten.
2. `check.py`: `read_text` (`:77`) and `load_canon` (`:66`) open with
   `"utf-8-sig"`. With the BOM gone `\A---` matches again, so
   `_strip_non_prose` needs no change; `vale_findings` filters through
   `read_text` (`:284-289`) and follows.
3. Out of scope: `store.load_state` / `save_state` (no bug, see above);
   the engine's writers, which emit plain UTF-8; the prompt-file reads
   (`check.py:635`, `:764`), where a BOM only travels into the prompt
   text. The new simulator test joins its file's `__main__` list.

## Acceptance criteria

- [ ] A BOM-prefixed notes file yields every bullet, first one included,
      through the real CLI (`ingest.main`, with `ingest.ENGINE_HOME` and
      the home lock pointed at a temp dir) — pinned by
      `agentic-simulator/tests/test_ingest.py::test_a_bom_prefix_does_not_cost_the_first_bullet`
- [ ] A BOM-prefixed page keeps its frontmatter out of the prose: the
      `tags: [really]` page draws no adverb-fog finding and
      `check.sentences` returns the one real sentence — pinned by
      `verification/tests/test_check.py::a BOM-prefixed page keeps its frontmatter out of the prose`
- [ ] `read_text` strips a leading BOM, leaves plain UTF-8 alone, and
      still returns `None` for a non-UTF-8 file — pinned by
      `verification/tests/test_check.py::read_text strips a leading BOM and leaves plain UTF-8 alone`
- [ ] The first term of a BOM-prefixed canon lexicon matches exactly —
      pinned by `verification/tests/test_check.py::a BOM-prefixed canon lexicon still matches its first term`
