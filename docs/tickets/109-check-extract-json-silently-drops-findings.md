# 109 — `check.py`'s `_extract_json` silently drops a pass's findings

**Status:** proposed
**Priority:** P1 — silent wrongness: an adversarial pass's findings vanish and the queue reads as a clean pass
**Area:** `verification/check.py`, `verification/tests/test_check.py`
**Found by:** the 2026-12-21 code review, re-verified against main `def5101` on 2026-12-23

## Problem

`_extract_json` (`check.py:609-625`) returns the first thing
`JSONDecoder.raw_decode` accepts at any `[` or `{`, after stripping the
truncation marker (`:612`):

    cleaned = re.sub(r"\s*\[truncated\]\s*$", "", str(raw or ""))
    for i, ch in enumerate(cleaned):
        ...
            obj, _end = dec.raw_decode(cleaned, i)
            ...
            return obj, True

and `llm_findings` (`:644-646`) keeps only the mappings:

    items = out if isinstance(out, list) else [out]
    return [_decorate(f, ...) for f in items if isinstance(f, dict)]

Reproduced at `def5101`, `_complete` stubbed:

- A. `'Found [3] issues:\n[<3 findings>]'` → `_extract_json` returns
  `([3], True)`; `llm_findings` returns `[]`. Three findings gone, and
  the loud "no JSON in response" row does not fire, because `ok` is True.
- B. a truncated array `'[{"rule": "a", …}, {"rule"'` carrying the
  `\n\n[truncated]` marker `_complete` appends → the first object only
  (1 of 2+ findings), no truncation note: the marker is stripped at
  `:612` before decoding, the `[` fails, so the first `{` wins.
- C. a trailing comma (`[{…},]`) behaves like B: first object only.

A non-numeric preamble (`[three]`) is fine. `discriminate` (`:770-773`)
is loud — it requires an object and falls back to "no JSON in response".
Only the three array passes are silent.

## Proposal

1. `_extract_json(raw, expect_object=False)` keeps its signature and
   scans left to right: when a decode succeeds, record it and resume at
   its end (text inside a decoded value is never rescanned); scalars are
   ignored and scanning continues. `expect_object` is unchanged (first
   decodable dict). Otherwise the array with the most mapping elements
   wins (ties → earliest); with no array, the first dict; else nothing.
   That is what makes A and a preamble such as `Compare [1, 2]:` lose to
   the findings array.
2. `llm_findings`, after extraction:
   - an array with items but no mappings → one finding, note "the array
     held no objects — no findings could be read";
   - the reply carried `[truncated]` and the result is not a list → the
     objects that parsed, plus one `warning` finding: "reply was
     truncated at the token budget — only the N finding(s) that parsed
     are listed";
   - nothing decoded and the marker present → the existing "no JSON in
     response" note says the reply was truncated.
3. Out of scope: `_complete`'s budget doubling; retrying a truncated
   pass (it spends; the DM decides); the discriminator path.

## Acceptance criteria

- [ ] Repro A returns all three findings — pinned by
      `verification/tests/test_check.py::a bracketed numeric preamble does not swallow the findings array`
- [ ] A preamble array loses to the findings array — pinned by
      `verification/tests/test_check.py::the findings array beats a preamble array`
- [ ] Repro B returns what parsed plus exactly one truncation finding
      that passes `validate` — pinned by
      `verification/tests/test_check.py::a truncated array yields what parsed plus one truncation finding`
- [ ] An array of non-objects is reported, never an empty pass — pinned
      by `verification/tests/test_check.py::an array of no objects is reported, never an empty pass`
- [ ] A complete array followed by `[truncated]` still adds nothing —
      `verification/tests/test_check.py::llm_findings parses JSON despite trailing [truncated] and non-dict element`
      passes unedited
