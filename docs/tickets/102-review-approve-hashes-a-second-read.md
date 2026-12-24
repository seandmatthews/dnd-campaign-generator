# 102 — review approve hashes a second read, and writes the timeline unpinned

**Status:** proposed
**Priority:** P1 — an external edit made during an approve is silently overwritten
**Area:** `studio/routers/review.py`, `studio/timeline.py`, `studio/publication.py`, `studio/tests/test_statblock_fence.py`, `studio/tests/test_review.py`
**Found by:** the 2026-12-21 code review, re-verified against main `def5101` on 2026-12-23

## Problem

`approve_items` publishes with optimistic base revisions: `publish` re-hashes
each pinned path under the lock and refuses on a mismatch
(`studio/publication.py:467-474`). A pin is only honest when it hashes the
bytes the new text was built from. Two writes in `approve_items` break that.

1. Statblock fences (`studio/routers/review.py:678-696`). The page is read
   once for its content and again for its pin:

        raw = page_path.read_bytes().decode("utf-8")          # :679
        new_text = spine.apply_statblock_fence(raw, ...)      # :680-681
        ...
        if rel not in base:
            base[rel] = publication.file_revision(page_path)  # :696 — re-reads disk

   The comment at :690-694 says "pin the revision read this loop turn — an
   external edit lands as an honest 409". It does not: an Obsidian save
   between :679 and :696 is hashed as the expected base, `publish` sees a
   match, and text derived from the OLD bytes overwrites the edit.

2. `lore/timeline.yaml` (`studio/routers/review.py:698-702`).
   `_append_approved` reads the timeline (`timeline.load`, :415) and the new
   document is published with NO `base` entry unless the draft's own
   `base_revisions` carries one. loregen deliberately omits it
   (`studio/loregen.py:570-575`, "the timeline is a FEED here, not a pin",
   ticket 40), so an edit to the timeline anywhere between the read and the
   publish (:749) is overwritten with no check at all.

Reproduced against `def5101` on a scratch campaigns root, driving the real
`approve_items`:

- fence path — a hand-edit written between :679 and :696 (interposed at the
  `apply_statblock_fence` call): result `fences: 1`, no 409, the edit is
  gone. Control with the edit already on disk: kept, fence applied.
- timeline path — an entry appended at `timeline.load`'s return: result
  `entries: 1`, no 409, the entry is gone.

## Proposal

One rule: pin the revision of the bytes that were read, never a later read.

1. Add `publication.revision_of_raw(data: bytes) -> str` — the sha256 that
   `file_revision` computes, factored out — beside `revision_of_bytes`.
2. Fence branch: read the page once (`page_bytes = page_path.read_bytes()`;
   `raw = page_bytes.decode("utf-8")`) and pin
   `base[rel] = publication.revision_of_raw(page_bytes)`. Keep the
   `if rel not in base` precedence: a generated draft's recorded pin wins.
3. Timeline: add `timeline.load_with_revision(campaign_dir)` returning
   `(doc, entries, revision)`, where `revision` hashes the RAW bytes read
   (not `read_text`, which folds CRLF to LF); `timeline.load` becomes a
   wrapper, so `studio/proposal_flows.py:162` is untouched. `_load_timeline`
   and `_append_approved` hand the revision back, and `approve_items` does
   `base.setdefault("lore/timeline.yaml", revision)` beside the
   `_append_approved` call (:699).

This does not re-pin the timeline at generation time: loregen still records
nothing, and an edit that landed before the approve's own read is not a
conflict. Only the read-to-publish window inside one request is fenced.

Out of scope: the legacy-client pending-file write (no `expected_revision`
means no `base[inside]`), which has the same shape by inspection; the
week-accept path (`studio/proposal_flows.py:160-171`), which publishes
under its manifest's own `base_revisions` (:127).

## Acceptance criteria

- [ ] A hand edit to the fenced page that lands between the read and the
      pin is a 409, the edit stays, and the pending file is untouched —
      pinned by `studio/tests/test_statblock_fence.py::test_fence_approve_pins_the_revision_of_the_bytes_it_read`
- [ ] An edit to `lore/timeline.yaml` between `timeline.load` and the
      publish is a 409 and stays — pinned by
      `studio/tests/test_review.py::test_approve_pins_the_timeline_it_read`
- [ ] Existing contracts hold — pinned by the unchanged passes of
      `studio/tests/test_statblock_fence.py::test_recorded_base_revision_makes_a_hand_edit_an_honest_409`
      (a draft's recorded pin still wins),
      `studio/tests/test_statblock_fence.py::test_hand_authored_doc_without_base_revisions_applies`
      (a clean approve still lands) and
      `studio/tests/test_review.py::test_approve_lands_exact_canon_repeat`
      (an edit that predates the read still lands, ticket 40)
