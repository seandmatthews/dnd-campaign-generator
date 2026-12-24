# 133 — Move the bundled companion to dcg-avtt-integration v0.6.0 (Atlas 0.24.0)

**Status:** completed (2026-12-23)
**Priority:** P2 — a bundle on the old pin publishes scenes with a crash, or to `_inbox/`
**Area:** `release/build_release.py`, `studio/tests/test_build_release.py`, `dnd-mapping/tests/`, `docs/for-new-gms/ATLAS.md`

## Problem

The release bundles the companion at v0.2.0, which is pinned to Atlas VTT 0.7.1. Atlas is now at
0.24.0. On a vault running a current Atlas, the v0.2.0 publisher sees a version it was not tested
against and puts scenes in `atlas-vtt/_inbox/` instead of publishing them.

The older companions also crash on their own success line when their output is piped under a Windows
locale: the files are written, then the process exits 1 and later sites are skipped. That is how the
studio's **Publish site scene** button runs it. Fixed in companion ticket 24.

## Proposal

Pin the companion at tag v0.6.0, commit `f5d21eb15d325bd9410165b9772eed60840fc015`.

## Acceptance criteria

- [x] `COMPANION_TAG` and `COMPANION_REV` name v0.6.0 and its commit, and the pin test agrees.
- [x] `ensure_companion()` re-clones the build cache at that commit.
- [x] An app payload built from this tree is stamped `v0.6.0+atlas-0.24.0`.
- [x] The vendored importer port is re-read against the new tag.
- [x] The fast tier and ruff are green.

## Implementation notes

- `src/avtt/scene.py` and `src/avtt/uvtt.py` are identical at v0.2.0 and v0.6.0, so
  `dnd-mapping/tests/atlas_import_port.py` changes only in the version it cites.
- `docs/for-new-gms/ATLAS.md` said the scenes publisher was still waiting on its golden capture and
  always handed over the `.uvtt`. It now says when the `_inbox/` fallback happens.
- The trial payload was built with `--app-payload-only` into a scratch folder. No release was cut:
  installed studios get this companion with the next generator release.
- The integration tier was not run; no engine code changed.
