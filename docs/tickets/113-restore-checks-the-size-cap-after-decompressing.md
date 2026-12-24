# 113 — restore checks the size cap after decompressing the entry

**Status:** proposed
**Priority:** P2 — a small hostile archive can exhaust memory before any check runs
**Area:** `studio/export_campaign.py`, `studio/tests/test_export.py`
**Found by:** the 2026-12-21 code review, re-verified against main `def5101` on 2026-12-23

## Problem

`restore()` has two zip-bomb ceilings, `MAX_RESTORE_FILES` and
`MAX_RESTORE_BYTES` (`studio/export_campaign.py:94-96`, ticket 73), but the
byte cap is applied after the damage:

    data = z.read(member)                      # :341 — the whole entry, in RAM
    total_bytes += len(data)                   # :342
    if total_bytes > MAX_RESTORE_BYTES:        # :343 — only now
        raise SystemExit("error: archive exceeds maximum restored size ...")

`z.read` decompresses everything first, so the cap can only refuse a bomb
that already fit in memory. `manifest.json` has no cap at all:
`json.loads(z.read(MANIFEST).decode("utf-8"))` (:245-247) runs before any
count exists.

Reproduced against `def5101` with the cap patched to 1,000 bytes (the
module documents it as patchable) and `ZipFile.read` instrumented:

- a 261 KB archive whose one member expands to 268,435,456 bytes: all
  268 MB were materialized before the cap tripped;
- a 268,435,603-byte `manifest.json` was read in full and `restore`
  returned normally ("load check OK") — no check looks at it.

The existing pin (step 3 of
`test_restore_atomic_and_rejects_hostile_members`) only shows that a small
archive trips a tiny cap.

## Proposal

1. Bound each member BEFORE decompressing it, without trusting the
   archive's own header (the central directory's `file_size` is written by
   whoever built the archive and may lie). Read the member streamed —
   `with z.open(member) as fh:` — and read at most
   `MAX_RESTORE_BYTES - total_bytes + 1` bytes; one byte over is the
   existing "archive exceeds maximum restored size" refusal, now naming
   the member. `ZipExtFile.read(n)` returns at most `n` bytes, so a lying
   header costs nothing. A `file_size` that is already too large is
   refused before the member is opened (cheaper, same message).
2. Cap the manifest with its own constant, `MAX_MANIFEST_BYTES = 4 MiB` (a
   real manifest is a few KB): read at most `MAX_MANIFEST_BYTES + 1` bytes
   the same way; longer is
   `SystemExit("error: manifest.json exceeds N bytes — not an export archive")`.
   A separate constant, so the existing step-3 pin (cap 10, larger
   manifest) still trips on its member as it does today.
3. Everything else is unchanged: hash-verify in memory, the staging dir,
   `load_check`, the rename.

Out of scope: the export side (it reads real files under the campaign
lock); streaming members to disk (the in-memory verify is deliberate).

## Acceptance criteria

- [ ] An oversized member is refused without being decompressed past the
      cap — a spy on the member stream sees no read larger than
      `MAX_RESTORE_BYTES + 1` — whether its size field is honest or lies,
      and nothing is written under `--into` — pinned by
      `studio/tests/test_export.py::test_restore_refuses_an_oversized_member_before_decompressing_it`
- [ ] An oversized `manifest.json` is refused before any member is read —
      pinned by
      `studio/tests/test_export.py::test_restore_refuses_an_oversized_manifest`
- [ ] Existing contracts hold — pinned by the unchanged passes of
      `studio/tests/test_export.py::test_restore_atomic_and_rejects_hostile_members`,
      `studio/tests/test_export.py::test_restore_refuses_tampered_archive` and
      `studio/tests/test_export.py::test_restore_to_new_directory_verifies_and_loads`
