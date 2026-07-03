# Contribution Notes (Personal)

Working notes for eventually upstreaming the fixes from the 2026-07-02 session
to `Cerdore/gdb-cli`. Not intended for check-in.

## Status (2026-07-02)

**Fork:** `fordsfords/gdb-cli` on GitHub. `upstream` remote points at
`Cerdore/gdb-cli`; `origin` points at the fork.

**Local branches, all pushed to `origin`:**

- `fix/launcher-path-quoting` — 1 commit `017e315`
- `fix/gdb-source-file-nameerror` — 1 commit `b669865`
- `fix/type-code-flt-typo` — 1 commit `fb6c1e7`
- `main` — merged all three via `--no-ff` octopus merge (`ebb5134`) so the
  local install (`pipx install --editable`) is a working tool. This merge
  commit exists only on the fork; it will not be part of any PR.

**PRs:** not yet opened. When ready, visit the URLs below (each auto-fills
base = `Cerdore/gdb-cli:main`, head = `fordsfords/gdb-cli:<branch>` —
verify before submitting):

- <https://github.com/fordsfords/gdb-cli/pull/new/fix/launcher-path-quoting>
- <https://github.com/fordsfords/gdb-cli/pull/new/fix/gdb-source-file-nameerror>
- <https://github.com/fordsfords/gdb-cli/pull/new/fix/type-code-flt-typo>

**End-to-end verified:** `gdb-cli load` against a real core dump reaches
`state: "ready"` and returns a valid backtrace, exercising all three fixes
in the merged `main`.

## The three bugs

### 1. Path quoting in launcher (blocking; total outage)

**File:** `src/gdb_cli/launcher.py`
**Introduced by:** commit `1d00a72` ("fix: resolve 11 medium-priority issues"),
item #11 "escape file paths in GDB command strings to prevent injection."
**Symptom:** every `gdb-cli load` hangs in `state: "loading"` forever.
**Evidence:** `~/.gdb-cli/sessions/<id>/gdb.log`:
```
'/home/.../gdb_rpc_server.py': No such file or directory.
Python Exception <class 'NameError'>: name 'start_server' is not defined
```

**Root cause:** `_escape_gdb_arg()` wraps every path in single quotes, then feeds
the quoted string to GDB commands like `source`, `file`, `core-file`,
`directory`, `set sysroot`, `set solib-absolute-prefix`, and
`target extended-remote`. These commands take the entire rest-of-line as one
literal filename/target string — they do not do shell-style quote stripping.
GDB then tries to open a file whose name literally begins with a single-quote
character and fails.

**Fix:** split `_escape_gdb_arg` into two helpers with distinct contracts:
- `_gdb_filename_arg(path)` — returns the path unquoted; rejects NUL and
  newline characters (the only chars that would break out of a `-ex` line).
- `_python_str_literal(s)` — returns `repr(s)`, for embedding string values
  inside `python ...` -ex commands.

Then route each caller to the correct helper. Also cleans up the ad-hoc JSON
escaping in `_build_server_commands` (was doing `.replace('"', '\\"')` and
`str(session_meta)` — both replaced by proper `repr()`).

**Tests:** `tests/test_launcher_escaping.py` (6 new tests, all pass).

### 2. `__file__` NameError under GDB `source` (blocking; masked by bug 1)

**Files:** `src/gdb_cli/gdb_server/handlers.py`,
`src/gdb_cli/gdb_server/gdb_rpc_server.py`
**Symptom:** after bug 1 is fixed, GDB log shows:
```
Python Exception <class 'NameError'>: name '__file__' is not defined
```

**Root cause:** both modules had
```python
_server_dir = os.environ.get("GDB_CLI_SERVER_DIR", str(Path(__file__).parent))
```
GDB's `source` command runs `.py` files in a namespace where `__file__` is
not set. The launcher always sets `GDB_CLI_SERVER_DIR`, so the fallback
value is never used — BUT Python evaluates default arguments eagerly, so
`Path(__file__)` is invoked anyway and raises `NameError`.

**Fix:** make the fallback lazy:
```python
_server_dir = os.environ.get("GDB_CLI_SERVER_DIR")
if _server_dir is None:
    _server_dir = str(Path(__file__).parent)
```

**Tests:** covered by the existing e2e test suite (which now passes end-to-end
once both bugs 1 and 2 are fixed).

### 3. `TYPE_CODE_FLOAT` typo in value formatter (non-blocking; latent)

**File:** `src/gdb_cli/gdb_server/value_formatter.py:90`
**Symptom:** on any frame containing a `float`/`double` local, `bt --full`
returns `"error": "module 'gdb' has no attribute 'TYPE_CODE_FLOAT'"` for
that variable.

**Root cause:** the real GDB Python API attribute is `gdb.TYPE_CODE_FLT`.
There is no `TYPE_CODE_FLOAT` in `gdb.*` and never has been.

**Fix:** rename the constant. One-line change.

**Tests:** no float unit test exists (would need real GDB, so it's an
e2e test); the visible symptom in `bt --full` output is the evidence.

## Compatibility analysis: will the author's setup break?

The natural question is whether these are versioning issues where the
"buggy" code actually works for the author. Analysis for each:

**Bug 3 (`TYPE_CODE_FLOAT`):** ruled out. This attribute has never existed
in any version of GDB. If the author's GDB accepted it, that code path was
simply never exercised (no float locals in their manual testing). The rename
strictly restores intended behavior.

**Bug 2 (`__file__`):** GDB `source` not setting `__file__` is stable,
well-documented behavior across GDB versions and OSes. The reason the code
didn't crash for the author is Python's eager-default-evaluation quirk
combined with the fact that `GDB_CLI_SERVER_DIR` is always set by the
launcher — but that doesn't save you, because the default expression runs
regardless. So either the author never hit this path (see below), or their
Python behaved differently. Python's eager default evaluation has been
constant since Python 1.x. Ruled out as version-dependent.

**Bug 1 (path quoting):** the strongest claim to defend. GDB's `source`,
`file`, `core-file`, `directory`, `set sysroot`, and `target extended-remote`
all consume rest-of-line as one literal argument. This is stable across GDB
versions on Linux, macOS, and BSD. There's no plausible GDB configuration
in which `source '/path/to/file.py'` opens `/path/to/file.py` — the quotes
become part of the filename.

**Most likely explanation** for the buggy code shipping: the e2e test suite
doesn't actually run on the author's CI. `.github/workflows/ci.yml` runs
`pytest tests/ -v` on `ubuntu-latest`. The `core_file` fixture in
`tests/conftest.py` tries to generate a core dump via
`resource.setrlimit(RLIMIT_CORE, ...)`, but GitHub Actions runners have
kernel-level restrictions on core dumps (systemd-coredump handles them,
`/proc/sys/kernel/core_pattern` is not writable). The fixture returns
`None`, `crash_test_binary` skips, and the e2e tests silently pass. Bug 1
was introduced in the AI-assisted `1d00a72` cleanup pass
(`Co-Authored-By: Claude Opus 4.7`); unit tests still passed, CI stayed
green, and there's no evidence anyone ran an actual `gdb-cli load` after
that commit.

**Regional/distribution angle:** GDB, Python, glibc, and the ELF core-dump
format are all upstream and standardized. Mainland Chinese shops
(Alibaba, Tencent, ByteDance, Huawei, state entities) commonly run Ubuntu,
RHEL/CentOS/Rocky, OpenEuler (Huawei), Kylin, Anolis (Alibaba's RHEL fork).
None ships a GDB with different command-parsing semantics. The
`/opt/rh/gcc-toolset-13/` path in the README is standard Red Hat Software
Collections — a newer build of the same GDB source. Not a factor.

**Would our fixes break the author's system?** No. All three changes are
strictly more permissive:
- Bug 1: removing quotes from `source /path/to/file.py` works on every GDB;
  the *quoted* form is what's fragile.
- Bug 2: making `__file__` lazy only affects the case where
  `GDB_CLI_SERVER_DIR` is set, which the launcher always sets. Behavior
  is unchanged when the env var is present (which is the only path that
  matters in practice).
- Bug 3: `TYPE_CODE_FLT` is the real attribute name. If `TYPE_CODE_FLOAT`
  "worked" for anyone it was because the branch never executed.

**One version dimension to acknowledge in the PR:** the README notes GDB's
embedded Python may be 3.6.8 (RHEL 7 / CentOS 7). Verified our fixes are
3.6.8-compatible — `repr()`, `os.environ.get()`, `TYPE_CODE_FLT` all work
on 3.6.8.

## Suggested PR workflow

1. **Fork on GitHub UI.** Click Fork on `Cerdore/gdb-cli` — creates
   `<yourhandle>/gdb-cli`.

2. **Repoint the local clone:**
   ```
   git remote rename origin upstream
   git remote add origin git@github.com:<yourhandle>/gdb-cli.git
   git remote -v
   ```

3. **Branch strategy:** one branch per PR, one commit per logically
   independent fix. Bundling is acceptable here because all three bugs
   restore end-to-end functionality — a single PR with three clean commits
   is a defensible package. Split if the maintainer requests.

   Suggested commit boundaries:
   - `fix(launcher): don't shell-quote paths for GDB filename commands`
   - `fix(gdb_server): make __file__ fallback lazy — GDB source doesn't set it`
   - `fix(value_formatter): gdb.TYPE_CODE_FLOAT → TYPE_CODE_FLT`

4. **Do NOT include in the PR:**
   - `CLAUDE.md` — editor-specific, may not be wanted in-tree
   - `skills/gdb-cli/SKILL.md` edits — mix taste (safety warnings, cleanup
     step) with fact (`locals-cmd` → `locals`). Only the factual fix belongs
     upstream, and only if reduced to that one item.
   - This `contrib.md` file — personal notes.

5. **PR description framing** (draft):
   > This PR restores end-to-end functionality of `gdb-cli load`, which
   > currently hangs in `state: "loading"` on any invocation. Three
   > independent bugs, one commit each:
   >
   > 1. Path quoting: `_escape_gdb_arg` wraps paths in single quotes, but
   >    GDB's `source`/`file`/`core-file`/`directory`/`set sysroot`/
   >    `target extended-remote` commands take rest-of-line literally.
   >    Introduced in `1d00a72` item #11.
   > 2. `__file__` NameError: GDB `source` doesn't set `__file__`, and
   >    `os.environ.get(key, Path(__file__).parent)` evaluates the default
   >    eagerly, so the fallback fires even when the env var is set.
   > 3. `gdb.TYPE_CODE_FLOAT` → `TYPE_CODE_FLT`. The former doesn't exist
   >    in the GDB Python API.
   >
   > **Reproducer:** fresh `pipx install --editable .`, then
   > `gdb-cli load --binary <any binary> --core <any core>`. Session
   > hangs in loading; `~/.gdb-cli/sessions/<id>/gdb.log` shows the two
   > underlying errors.
   >
   > **Suspected reason this passed CI:** `.github/workflows/ci.yml` runs
   > `pytest tests/ -v` on `ubuntu-latest`. The `core_file` fixture in
   > `tests/conftest.py` can't actually generate a core dump on GitHub
   > runners (RLIMIT_CORE not effective under systemd-coredump), so the
   > e2e tests skip silently. Ran the full suite locally with a real core
   > file after these fixes and the previously-skipped tests pass.
   >
   > **Added:** `tests/test_launcher_escaping.py` — 6 regression tests
   > for the path-handling change. Pure-Python, no GDB required.

## Files changed in this session

Committable (all upstream-worthy):
- `src/gdb_cli/launcher.py`
- `src/gdb_cli/gdb_server/handlers.py`
- `src/gdb_cli/gdb_server/gdb_rpc_server.py`
- `src/gdb_cli/gdb_server/value_formatter.py`
- `tests/test_launcher_escaping.py` (new)

Personal / not for upstream:
- `CLAUDE.md` (new)
- `skills/gdb-cli/SKILL.md` (edited — mostly taste, one fact-fix)
- `contrib.md` (this file)
