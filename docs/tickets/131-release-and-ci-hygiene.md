# 131 — Release and CI hygiene: port match, 7z codepage, `llm.env.*`, lint list, anonymous proof

**Status:** proposed
**Priority:** P3 — hygiene: five small defects in the release builder and the workflows
**Area:** `release/build_release.py`, `.gitignore`, `.github/workflows/ci.yml`, `.github/workflows/release.yml`, `docs/WORKFLOW.md`
**Found by:** the 2026-12-21 code review; re-verified against main `def5101` on 2026-12-23

## Problem

### A. `kill_port()` matches a substring of the netstat line
`release/build_release.py:623-630` selects rows with `f":{port}" in ln and "LISTENING" in ln`
— `:8791` is also inside `:87910`…`:87919`. Check 2026-12-23: the real `kill_port(8791)` with
`subprocess.run` faked (rows for `:8791` pid 1111, `:87910` 2222, `:87919` 3333, `:18791` 4444)
returned `{1111, 2222, 3333}` and issued `taskkill /F /T /PID` for each. The builder's ports
are 8791, 8793, 8795, 8797 (`:163-164`).

### B. `list_payload_files()` decodes 7z's OEM output as UTF-8
`:918` runs `[sevenzr, "l", "-slt", archive]` and `:920` decodes it as `"utf-8", errors="replace"`;
no `-sccUTF-8`. Check 2026-12-23 with `release/cache/7zr.exe` (OEM codepage 437) on five names:
the real function returned `_-_________-_.txt` for `Ж-кириллица-Ж.txt`, `___.txt` for `日本語.txt`
and `caf<U+FFFD>-<U+FFFD>n<U+FFFD>code.txt` for `café-ünïcode.txt`; with `-sccUTF-8` the same
parser recovers all five. Loud by design (`:912-917`), but one accented filename — a
`--campaigns` copy, a vendored fixture — fails a full build at `verify_payload_sets()`.
`--app-payload-only` lists through `zipfile` and is not affected.

### C. `.gitignore` ignores the exact name `llm.env` only
`.gitignore:23` is `llm.env`; `git check-ignore -v llm.env.local llm.env.bak` matches nothing
(unanchored, so `studio/llm.env` is caught). `release/build_release.py` already treats the
variants as live keys: `IGNORE_BASE` carries `"llm.env*"` (`:176-179`) and `_is_key_file()`
(`:223-229`) names "llm.env / llm.env.* except the tracked llm.env.example".

### D. The lint list skips two test trees
`.github/workflows/ci.yml:92` and `.github/workflows/release.yml:49` pass the same eight targets
as `docs/WORKFLOW.md:63-67`; `dnd-mapping/tests` and `verification/tests` are in none of the
three, while `agentic-simulator/tests` and `studio` (so `studio/tests`) are. Lane 92 pinned the
ruff version, not the list.

### E. The "anonymous" proof carries a token
`.github/workflows/release.yml:138-143` — the step "Anonymous download proof (the public gate)"
sets `env: GH_TOKEN: ${{ github.token }}` and runs
`gh api "repos/$env:GITHUB_REPOSITORY/releases/tags/$env:GITHUB_REF_NAME"`. Only the asset GET
(`:150`, `Invoke-WebRequest`) is anonymous. The updater reads its metadata from
`/releases/latest` with no credentials (`release/templates/update.cmd:49`, `:111` at `def5101`);
that request never runs in CI.

## Proposal

A. `kill_port()`: on rows of ≥ 5 columns (`ln.split()`), take it when `parts[3] == "LISTENING"`
   and the local address ends in exactly that port (`parts[1].rsplit(":", 1)[1] == str(port)`);
   the PID is `parts[-1]`.
B. `list_payload_files()`: add `-sccUTF-8`; rewrite the docstring, which documents the lossy
   read as intended.
C. `.gitignore`: `llm.env`, `llm.env.*`, `!llm.env.example`.
D. Add `dnd-mapping/tests verification/tests` to `ci.yml:92`, `release.yml:49` and the WORKFLOW.md
   Lint paragraph. Both trees were run under the lock's ruff 0.16.9 on 2026-12-23
   (`ruff check dnd-mapping/tests verification/tests` → `All checks passed!`), so this is a list
   change with nothing to fix; the pin below keeps the list equal to WORKFLOW.md's.
E. Drop the proof step's `env:` block; fetch the metadata with `Invoke-RestMethod` on the same
   tag URL. Out of scope, needs a ruling: also asserting `/releases/latest` names the tag — it
   is what the updater reads, and false for a pre-release. The port numbers themselves stay.

## Acceptance criteria

- [ ] A: `taskkill` runs for the exact-port listener only — pinned by
      `studio/tests/test_build_release.py::test_kill_port_matches_the_exact_listening_port` (faked
      `subprocess.run`, the pattern in `test_release_security_and_exclusions`; rows for `:8791`,
      `:87910`, `:87919`, `:18791`, an ESTABLISHED and a UDP row)
- [ ] B: the `7zr l -slt` argv carries `-sccUTF-8` — pinned by
      `studio/tests/test_build_release.py::test_list_payload_files_asks_7z_for_utf8_names`
- [ ] C: `git check-ignore -q` exits 0 for `llm.env.local`, `llm.env.bak`, `studio/llm.env`;
      1 for the tracked `llm.env.example` — pinned by
      `studio/tests/test_release_seams.py::test_llm_env_variants_are_ignored_but_the_example_is_not`
- [ ] D: the Lint step of ci.yml and release.yml passes `dnd-mapping/tests` and
      `verification/tests`, identical to the WORKFLOW.md Lint span — pinned by
      `studio/tests/test_build_release.py::test_lint_step_covers_every_python_test_tree`
- [ ] E: the "Anonymous download proof" step of release.yml sets no `GH_TOKEN` and fetches with
      `Invoke-RestMethod` — pinned by
      `studio/tests/test_build_release.py::test_release_proof_step_is_anonymous`
