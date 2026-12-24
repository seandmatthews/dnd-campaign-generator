# 112 — the doctor needs PyYAML to say PyYAML is missing

**Status:** proposed
**Priority:** P2 — the diagnostic tool cannot run in its one intended situation
**Area:** `studio/doctor.py`, `studio/tests/test_doctor.py`, `studio/tests/test_doctor_fix.py`
**Found by:** the 2026-12-21 code review, re-verified against main `def5101` on 2026-12-23

## Problem

`doctor.py` promises "Stdlib only at module level: the doctor must run when
fastapi/uvicorn/yaml are exactly the things missing" (:10-11) and then
does `import spine` at :46 — and spine needs yaml (`studio/spine.py:27`).
With PyYAML absent, `python studio/doctor.py` dies with a traceback
instead of a diagnosis. Reproduced against `def5101` with `yaml` blocked
at import:

    ModuleNotFoundError: No module named 'yaml'
      doctor.py:46 in <module>: import spine
      spine.py:27 in <module>: import yaml

`run.py`'s friendly boot path degrades with it: `_import_failed`
(`studio/run.py:41-49`) wraps `import doctor` in `except Exception`, so it
prints "(the doctor could not run to say more)" (:49) and the generic pip
line — no crash, but the per-module detail is lost.

Dropping :46 is not enough. Ten call-time imports of a studio module
(`engines` at :164, :240, :329, :433, :592, :907, :963; `canon` at :188,
:457; `links` at :388) all pull in spine, and five checks use `spine`
directly (:355-:508); `run_all_checks` (:877-890) would raise at
`check_node` instead.

Second half, `--fix`: `apply_fixes` shows a failed repair's stdout only
(:1126-1133) and then says "FAILED (exit N) — see the output above", while
`_run_repair` (:1142-1144) captures stderr separately. pip and npm report
their errors on stderr, so "the output above" is empty or a progress line.
Reproduced: a repair whose stderr alone carried `ERROR: No matching
distribution found` showed the user `| Collecting foo` and the FAILED line.

## Proposal

1. Remove the module-level `import spine`.
2. In `run_all_checks`, the stdlib-only checks always run: `check_python`,
   `check_imports`, `check_uv`, `check_vale` and the LLM checks
   (`llm_client` is stdlib-only). Every other check runs only when the
   studio's own import chain works — a module-level `_studio_importable()`
   that tries `import spine` once and caches the answer — and otherwise
   emits one finding in its slot: `ok` False, `required` True, detail
   "skipped: the studio's own modules do not import — fix the FAIL line(s)
   above first". `report()` then answers `ok: False` with the imports
   check naming the missing module.
3. `--fix` and `--migrate-data-root` refuse up front with the same
   sentence (exit 1) when not importable, instead of tracebacking at
   `import engines`.
4. `apply_fixes`: on a failed repair print the last lines of BOTH streams
   — stdout as today, then stderr lines prefixed `!` — and keep the FAILED
   line. On success, stdout only.

Out of scope: `check_imports` itself (already stdlib, already names the
module); the `/api/doctor` route, which cannot run without yaml anyway.

## Acceptance criteria

- [ ] In an interpreter where `yaml` cannot be imported, `import doctor`
      and `doctor.report(live_llm=False)` complete: no exception, `ok` is
      False, the imports check names `yaml`, and each studio-dependent
      check reports the "fix the FAIL line(s) above" finding — pinned by
      `studio/tests/test_doctor.py::test_doctor_runs_when_the_studio_modules_cannot_import`
- [ ] `run.py`'s boot fallback prints the doctor's detail for the missing
      module and not "(the doctor could not run to say more)" — pinned by
      `studio/tests/test_doctor.py::test_run_py_boot_fallback_names_the_missing_module`
- [ ] A failed repair's stderr is shown — pinned by
      `studio/tests/test_doctor_fix.py::test_apply_fixes_shows_stderr_of_a_failed_repair`
- [ ] Existing contracts hold — pinned by the unchanged passes of
      `studio/tests/test_doctor.py::test_import_check` and
      `studio/tests/test_doctor_fix.py::test_apply_fixes_reports_failure_and_continues`
