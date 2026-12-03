# 72 — Path containment fixes in proposals, sessions, review, and publication

**Status:** completed (2026-12-02; 117 passed across `test_hardening`, `test_sessions`, `test_review`, `test_statblock_fence`, `test_publication`)
**Priority:** P1 — arbitrary host file read (including `llm.env` / API keys) via crafted campaign data; subdirectory bypass in review approve/delete
**Area:** `studio/proposals.py`, `studio/sessions.py`, `studio/routers/review.py`, `studio/publication.py`, `studio/spine.py`
**Found by:** adversarial review 2026-12-02

## Problem

1. **Arbitrary host file read & unvalidated writes in `studio/proposals.py:124-135, 290-298`:**
   - `proposals.load()` reads extra manifest artifacts via `(bdir / rel).read_text(encoding="utf-8")` + `yaml.safe_load(...)` with zero containment validation. In Python `pathlib`, an absolute `rel` (e.g. `C:/Users/<user>/.zcode/v2/provider_config.json`) discards `bdir` completely, and `../../../../llm.env` escapes the campaign root. Importing a crafted campaign archive and calling `GET /api/campaign/{name}/simulation/proposal` parses and returns host files (including API keys) in `extra`. Non-string `rel` values also raise unhandled `TypeError` (500).
   - `proposals.create()` writes `bdir / "artifacts" / f"{fname}.yaml"` and `bdir / "artifacts" / "chronicle" / fn` without validating `fname` or `fn`.
   - `proposals._bundle()` (lines 51-56) does not reject Windows reserved device names (`CON`, `NUL`, `AUX`, `COM1`–`9`, `LPT1`–`9`) or trailing dots/spaces, and `proposals.load()` (lines 252, 258) uses universal-newline `read_text()`, silently folding CRLF to LF on staged exact-byte artifacts.
2. **Arbitrary host file read in `studio/sessions.py:319, 1205-1228`:**
   - Unlike `load_decision()` (`sessions.py:1197-1202`), `read_notes()` and `session_detail()` join `entry["file"]` (`sdir / Path(*entry["file"].split("/"))`) and `draft_id` (`sdir / "drafts" / f"{draft_id}.yaml"`) with zero validation. A crafted `sessions/<sid>/session.yaml` with `notes: [{file: "../../../../../llm.env", revision: "x"}]` returns `llm.env` verbatim in `GET /api/campaign/{name}/sessions/{id}`. Non-UTF-8 notes files also raise unhandled `500 UnicodeDecodeError`.
3. **Subdirectory bypass & statblock target gaps in `studio/routers/review.py:87-114, 582-609`:**
   - `_pending_file()` checks `PurePosixPath(inside).match(f"{sub}/{pat}")`. In `pathlib`, relative `.match()` matches from the right at *any* depth, so `archive/lore/pending-old.yaml` or `.studio-transactions/<tx>/before/lore/pending-1.yaml` passes `_pending_file()`, letting `/review/approve` or `/review/delete` act outside the top-level pending queue.
   - Statblock fence approval (`review.py:582-609`) does not require `.md`, does not reject `:` (Windows ADS/drive chars) or reserved names, and calls `page_path.read_bytes()` (following symlinks) before `publication._safe_target()` runs.
4. **Windows drive/control-char gaps in `studio/publication.py:237-241` and `studio/spine.py:721-725`:**
   - `publication._tx_path()` allows `:` (on Windows `Path(root) / "D:foo"` escapes `root`) and control chars (`\x00` raises unhandled `ValueError` 500).
   - `spine.valid_page_name()` allows leading dots (`.hidden`), contradicting its docstring.

## Proposal

1. `studio/proposals.py`:
   - Validate every `rel` in `load()` is a `str`, resolves strictly inside `bdir.resolve()`, and contains no `..`, `:`, backslashes, or control chars; raise `ProposalError` on violation. Validate `fname` and `fn` in `create()` as safe filenames (no separators, no `..`, no reserved names).
   - Reject Windows reserved device stems and trailing dots/spaces in `_bundle()`.
   - Read staged `state.yaml` and chronicles via `.read_bytes().decode("utf-8")` (preserving exact CRLF/LF bytes).
2. `studio/sessions.py`:
   - Validate `entry["file"]` resolves strictly inside `sdir.resolve()` (rejecting `..`, absolute paths, `:`, backslashes, control chars) and validate `draft_id` against `_ID_RE` before joining.
   - Catch `UnicodeDecodeError` alongside `OSError` in `read_notes()` and `session_detail()` (degrading to `None` or raising `SessionError`).
3. `studio/routers/review.py`:
   - Replace `PurePosixPath(inside).match(...)` with exact 2-segment check: `parts = PurePosixPath(inside).parts; len(parts) == 2 and parts[0] == sub and fnmatch.fnmatchcase(parts[1], pat)`.
   - Validate statblock `target` via `publication._safe_target()` *before* reading disk, require `.md` suffix, and reject Windows reserved stems.
4. `studio/publication.py` & `studio/spine.py`:
   - Restrict `publication._tx_path()` to `[0-9A-Za-z][0-9A-Za-z._-]*` (no `:`, no control chars, no `..`, no reserved names).
   - Reject leading dots in `spine.valid_page_name()`.

## Acceptance criteria

- [x] `proposals.load()` raises `ProposalError` (422) on relative (`../../llm.env`), absolute (`C:/...`), and non-string `artifacts` entries, and preserves exact CRLF bytes — pinned by `studio/tests/test_hardening.py::test_proposals_load_blocks_path_traversal`
- [x] `sessions.session_detail()` and `read_notes()` refuse/block `..` and absolute paths in `notes[].file` and invalid `draft_id`, and do not 500 on non-UTF-8 files — pinned by `studio/tests/test_sessions.py::test_session_detail_blocks_path_traversal`
- [x] `review._pending_file()` refuses nested paths (`archive/lore/pending-1.yaml`, `.studio-transactions/tx/before/lore/pending-1.yaml`) with 422, and statblock approval refuses non-`.md` / `:` / symlink escapes — pinned by `studio/tests/test_review.py::test_pending_file_rejects_nested_subdirectories` and `test_statblock_fence.py::test_statblock_target_containment`
- [x] `publication._tx_path()` rejects `:` and NUL bytes; `spine.valid_page_name(".hidden")` returns `False` — pinned by `studio/tests/test_publication.py::test_tx_path_rejects_colon_and_nul`

## Implementation notes (2026-12-02)

- Added `_safe_bundle_path()` and `_safe_leaf_name()` in `studio/proposals.py` to enforce strict containment on extra artifacts (read and write) and chronicle filenames, tightened `_bundle()` against Windows reserved names and trailing dots/spaces, and switched staged `state.yaml`/chronicle reads to `read_bytes().decode("utf-8")` to preserve CRLF verbatim.
- Added `_safe_session_file()` in `studio/sessions.py` for `read_notes()` and `session_detail()`, validated `draft_id` with `_check_id()`, and caught `UnicodeDecodeError` alongside `OSError`.
- Replaced right-anchored `PurePosixPath.match()` in `studio/routers/review.py:_pending_file()` with an exact 2-segment `parts` + `fnmatch.fnmatchcase()` check, and validated statblock `target` (`.md`, no `:`, no reserved stems, `publication._safe_target()`) before disk reads.
- Tightened `publication._tx_path()` to `[0-9A-Za-z][0-9A-Za-z._-]*` (no `:`, control chars, reserved stems, or trailing dots) and rejected leading dots in `spine.valid_page_name()`.
