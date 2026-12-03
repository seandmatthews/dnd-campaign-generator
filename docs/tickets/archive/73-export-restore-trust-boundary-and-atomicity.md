# 73 — Close `export_campaign.py` trust-boundary bypasses, symlink exfil, and partial restores

**Status:** completed (2026-12-02; 21/21 passed in `studio/tests/test_export.py`)
**Priority:** P1 — `./` prefix bypasses all `EXCLUDES` on restore; `lore/.obsidian/` leaks on export; symlinks exfiltrate host files; restore is non-atomic and vulnerable to zip bombs
**Area:** `studio/export_campaign.py`
**Found by:** adversarial review 2026-12-02

## Problem

1. **Complete `EXCLUDES` bypass on restore via `./` and `//` (`studio/export_campaign.py:67-97, 211-225, 256-296`):**
   - `_safe_member()` rejects `..`, `\`, `:`, and leading `/`, but allows `.` segments and `//`. A crafted zip member `campaign/./.git/config`, `campaign/./.obsidian/plugins/evil/main.js`, or `campaign/./.studio-transactions/<tx>/manifest.json` passes `_safe_member()` as `"./.git/config"`.
   - `excluded("./.git/config")` runs `fnmatch.fnmatch("./.git/config", ".git/*")` → `False` for every anchored pattern, so `dest = target / "./.git/config"` writes directly into `target/.git/config` (or `.obsidian/plugins/` / `.studio-transactions/`).
2. **Nested exclusions missing & POSIX case sensitivity (`export_campaign.py:67-97`):**
   - `.obsidian/*`, `.git/*`, `.gitignore`, and `__pycache__/*` only match root level. Studio's own one-click Obsidian registration registers `<campaign>/lore`, creating `lore/.obsidian/` — which is exported and restored despite the ticket 64 comment claiming parity with `canon.WORKSPACE_IGNORE`.
   - `fnmatch.fnmatch` uses `os.path.normcase`, so on Linux/macOS `LLM.ENV`, `.GIT/config`, and `.OBSIDIAN/app.json` bypass `EXCLUDES`.
3. **Symlink exfiltration on export (`export_campaign.py:162-168`):**
   - `export()` walks `camp_dir.rglob("*")` and checks `p.is_file()` without checking `p.is_symlink()` or verifying `p.resolve()` stays within `camp_dir.resolve()`. A symlink inside a campaign pointing to `../../llm.env` is silently read and packed into the archive.
4. **Zip-bomb double RAM read, Windows reserved names, and dirty partial restore (`export_campaign.py:142, 259-327`):**
   - `restore()` calls `z.read(member)` **twice** per member into RAM (lines 277 and 282) with no per-file or total decompressed byte/count cap.
   - `_safe_member()` does not reject Windows reserved device names (`CON`, `NUL`, etc.), trailing dots/spaces, or case-colliding members (`lore/a.md` + `lore/A.md`).
   - `restore()` writes directly to `into/<campaign>` instead of staging in a sibling temp dir and renaming; any write error or `load_check()` failure leaves a corrupt half-restored campaign in `into/`.
   - `export()` writes the uncanonicalized `campaign` name into `manifest.json` and writes the zip non-atomically; `load_check()` mutates global `spine.CAMPAIGNS_ROOT` without synchronization.

## Proposal

1. Normalize and validate every archive member in `_safe_member()`:
   - Split on `/`, reject empty segments (`//`, trailing `/`), `.` and `..` segments, `\`, `:`, control chars, trailing dots/spaces per segment, and Windows reserved device stems (`spine.windows_hostile_stem`).
   - Detect case-folded duplicate member paths during restore and refuse.
2. Make `excluded(rel)` segment-aware and case-insensitive across all platforms:
   - Exclude if any path segment (lowercased) is in `{".git", ".obsidian", ".studio-transactions", ".studio-jobs", "__pycache__"}`, or equals `".gitignore"`, or starts with `"llm.env"`, or matches `simulation/forecasts/...`, or ends with `.pyc`/`.tmp`/`.bak`/`.log`.
3. Harden `export()`:
   - Canonicalize `campaign` via `spine.canonical_name(campaign)`.
   - Skip symlinks (with a warning) and verify `p.resolve()` lies inside `camp_dir.resolve()`.
   - Write the output zip to a temp file in `out.parent` and atomically `os.replace` onto `out`.
4. Harden `restore()`:
   - Read each member once (`data = z.read(member)`), enforcing configurable sanity limits (e.g., max member count and max total uncompressed bytes, e.g. 512 MB).
   - Stage extracted files into a unique sibling temp dir inside `into`, run post-write hash verification and `load_check()` against the staged tree (without mutating global `spine.CAMPAIGNS_ROOT` unsynchronized, or under a lock/subprocess/isolated root param), and atomically rename to `into/<campaign>`; clean up the temp dir on any failure.

## Acceptance criteria

- [x] `restore()` skips/refuses `campaign/./.git/config`, `campaign//llm.env`, `campaign/lore/.obsidian/workspace.json`, and uppercase `campaign/LLM.ENV` (even on POSIX) — pinned by `studio/tests/test_export.py::test_restore_blocks_dot_slash_nested_and_case_excludes`
- [x] `export()` refuses/skips symlinks escaping the campaign root and excludes `lore/.obsidian/` — pinned by `studio/tests/test_export.py::test_export_skips_symlinks_and_nested_obsidian`
- [x] `restore()` rejects Windows reserved filenames, case-colliding members, and oversized archives, and leaves no partial directory under `--into` when `load_check()` or write fails — pinned by `studio/tests/test_export.py::test_restore_atomic_and_rejects_hostile_members`

## Implementation notes (2026-12-02)

- Made `excluded()` in `studio/export_campaign.py` segment-aware and case-insensitive across all platforms (blocking `.git`, `.obsidian`, `.studio-transactions`, `.studio-jobs`, `__pycache__`, `.gitignore`, `llm.env*` at any depth, plus `simulation/forecasts/` and noise suffixes).
- Hardened `_safe_member()` to reject `.`, `..`, empty (`//`) segments, trailing dots/spaces, and Windows reserved device names (`spine.windows_hostile_stem`).
- Hardened `export()` to canonicalize campaign names, skip symlinks and out-of-tree paths, and write archives atomically via `mkstemp` + `_replace_with_retry`.
- Hardened `restore()` to read each member once, enforce `MAX_RESTORE_FILES` (10,000) and `MAX_RESTORE_BYTES` (512 MiB), reject case-colliding members, stage into a temporary sibling directory, verify hashes + `load_check()` (guarded by `_LOAD_CHECK_LOCK`), and atomically rename into place with guaranteed staging cleanup on failure.
