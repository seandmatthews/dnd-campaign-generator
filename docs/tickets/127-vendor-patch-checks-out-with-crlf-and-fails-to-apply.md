# 127 — The FMG vendor patch checks out with CRLF and does not apply

**Status:** proposed
**Priority:** P2 — `python setup-tools.py` exits 1 on a Windows checkout with `core.autocrlf=false`
**Area:** `.gitattributes`, `setup-tools.py`, `studio/tests/test_setup_tools.py`
**Found by:** the 2026-12-21 code review; re-verified against main `def5101` on 2026-12-23

## Problem

`dnd-mapping/vendor-patches/fmg/package-json.patch` is committed with LF and
governed only by `* text=auto` (`.gitattributes:1`; no rule names `*.patch`),
so Windows checks it out with CRLF:

    $ git ls-files --eol -- dnd-mapping/vendor-patches
    i/lf    w/crlf  attr/text=auto    …/fmg/package-json.patch
    $ git check-attr -a -- dnd-mapping/vendor-patches/fmg/package-json.patch
    text: auto

`setup-tools.py` applies that working-tree file as it lies
(`_apply_headless_patch`, `setup-tools.py:188-196`), and `_run` exits on a
non-zero rc (`:88-91`):

    _run(["git", "apply", str(PATCHES / "package-json.patch")], cwd=d)

FMG ships no `.gitattributes`, so its `package.json` follows the machine's
`core.autocrlf` alone. Checked 2026-12-23 in scratch repos — the real patch
bytes, the pinned FMG `package.json` (minus the added line) as preimage,
`git apply --check`, per-command `-c` overrides only:

| FMG `package.json` | patch | `core.autocrlf` | result |
|---|---|---|---|
| LF | CRLF | true | rc=1 `patch failed: package.json:56` / `does not apply` |
| LF | LF | true | applies |
| CRLF (fresh clone) | CRLF | true | applies |
| CRLF (fresh clone) | LF | true | applies |
| LF (fresh clone) | CRLF | **false** | **rc=1**, same error |
| LF (fresh clone) | CRLF | **input** | **rc=1**, same error |

How this repo checks the patch out under each setting (`* text=auto`): autocrlf=true → CRLF;
autocrlf=false → **CRLF** (`core.eol` defaults to the native ending); autocrlf=input → LF. So
"Checkout as-is, commit as-is" — an ordinary Git for Windows choice — fails `setup-tools.py`
on a fresh clone by default: patch CRLF, `package.json` LF. With autocrlf=true both files are
CRLF and it works — this machine's setting, which is why it was never seen. An LF patch applies
in every row. The manual recipe in `dnd-mapping/vendor-patches/fmg/README.md:35` shares it.

## Proposal

1. `.gitattributes`: add `*.patch text eol=lf`. The committed bytes are
   already LF (`i/lf`); only the checkout changes.
2. `_apply_headless_patch()`: apply an LF-normalised copy — read the patch's bytes,
   replace `\r\n` with `\n`, write them to a temporary file, `git apply` that (stdlib
   `tempfile`, removed afterwards). The attribute alone fixes fresh clones only: an existing
   checkout keeps its CRLF copy on disk until the file is checked out again — `git pull` does
   not rewrite it. Normalising reproduces the committed form exactly.
3. Pin both halves in `studio/tests/test_setup_tools.py`.

Out of scope: `headless-export.test.ts`, the other tracked file copied into
the clone — vitest ignores line endings and `fmg_runner_stale()` compares two
copies from the same checkout; any broader `.gitattributes` policy.

## Acceptance criteria

- [ ] `git check-attr text eol -- dnd-mapping/vendor-patches/fmg/package-json.patch`
      answers `text: set` and `eol: lf` — pinned by
      `studio/tests/test_setup_tools.py::test_vendor_patch_is_pinned_to_lf`
      (runs `git check-attr` at the repo root; git is already a prerequisite
      of this module)
- [ ] A CRLF copy of the patch applies to an LF `package.json` and leaves the file LF-only —
      pinned by `studio/tests/test_setup_tools.py::test_apply_headless_patch_normalises_line_endings`
      (a real one-commit repo from `_git_init_at_commit()`, the patch's context lines as
      `package.json`, a CRLF patch in a temporary `PATCHES`; asserts `d3-quadtree` present and
      no `\r` in the file). Neither new test drives `main()`, so the nine-driver count in
      `test_main_driving_tests_skip_without_node` (`:63`) is untouched
- [ ] On a fresh Windows clone with `core.autocrlf=false`,
      `git ls-files --eol -- dnd-mapping/vendor-patches/fmg/package-json.patch`
      reports `w/lf` and `python setup-tools.py` prints
      `[ready]    Fantasy-Map-Generator (world gen)` — a directly checkable
      claim, recorded in the Implementation notes when it lands
