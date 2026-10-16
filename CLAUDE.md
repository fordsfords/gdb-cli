# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

Setup and test:

```bash
pip install -e ".[dev]"      # editable install with pytest, pytest-cov, ruff
pytest tests/ -v             # run all tests
pytest tests/test_safety.py::test_readonly_blocks_kill -v   # single test
pytest tests/ --cov=src/gdb_cli --cov-report=html           # with coverage
ruff check src/ tests/       # lint (CI runs this — must pass)
ruff format src/ tests/      # format
```

CI runs on Python 3.8–3.12 (matrix in `.github/workflows/ci.yml`), but `pyproject.toml` declares `requires-python = ">=3.6.8"` and ruff's `target-version = "py37"` — this is intentional because GDB's embedded Python is often 3.6.8 (RHEL/CentOS GCC Toolset). Do not use syntax that requires >= 3.8 in code that runs inside the GDB server (`src/gdb_cli/gdb_server/`).

End-to-end tests need a real GDB with Python support. Build the crash test binary via `make -C tests/crash_test`; the `crash_test_binary` and `core_file` fixtures in `tests/conftest.py` handle this. E2E tests are skipped when GDB isn't available.

## Architecture

The system is a **thin CLI client** talking to a **GDB-embedded Python RPC server** over a Unix Domain Socket. Understanding this split is essential:

**`src/gdb_cli/` (client side)** — normal Python running as the user's CLI.
- `cli.py` — Click entrypoint (`gdb-cli` binary). Every subcommand resolves a session, opens `GDBClient`, calls one RPC, prints JSON.
- `launcher.py` — spawns GDB with a batch of `-ex` commands that (a) configure the run, (b) `source` the RPC server script, (c) call `start_server(...)`, then (d) load binary/core and call `set_ready()`. GDB's stdin is a **named FIFO** (`gdb.stdin` in the session dir) opened `O_RDWR | O_NONBLOCK` so GDB blocks on read instead of exiting on EOF.
- `client.py` — `GDBClient` connects to the socket, sends one JSON request per call, `shutdown(SHUT_WR)` to signal end-of-request, reads until EOF, then closes. **The socket is single-request-per-connection** — each `client.call()` reconnects.
- `session.py` — persists metadata to `~/.gdb-cli/sessions/<session_id>/meta.json` (atomic write via tempfile + rename). Idempotency helpers (`find_session_by_core`, `find_session_by_pid`, `find_session_by_remote`) let repeated `load`/`attach`/`target` return the existing session instead of duplicating.
- `safety.py` — command whitelist filter used in attach mode (`readonly` / `readwrite` / `full`). `quit`, `kill`, `shell`, `signal`, `detach`, `attach`, `target`, `python*` are always forbidden.
- `i18n.py` + `locales/{en,ru,zh_cn}.py` — the CLI's own strings are translated (env `LANG`/`LC_ALL`). The **`status`/`state`/`mode` fields in JSON output are stable machine-readable codes**; only `message` is locale-dependent (see `cli.py:38-40`).

**`src/gdb_cli/gdb_server/` (server side)** — runs inside GDB's Python interpreter.
- `gdb_rpc_server.py` — `GDBRPCServer` listens on the Unix socket in a **daemon accept thread**. The critical constraint: **that thread must never call the GDB API directly**. Every handler dispatch goes through `gdb.post_event(...)` + `queue.Queue` so it executes on the GDB main thread. The `before_prompt` event is what causes GDB to drain posted events.
- `handlers.py` — one function per RPC (`handle_eval`, `handle_backtrace`, `handle_threads`, etc.). Registered in `GDBRPCServer._register_builtin_handlers()`.
- `value_formatter.py` — turns `gdb.Value` into JSON-safe dicts with depth/element caps.
- `heartbeat.py` — timer that fires after `heartbeat_timeout` seconds of inactivity and does `detach; quit` on the main thread.

**Two-phase readiness.** `load` returns immediately with `status: "loading"` once the socket exists; symbol/core loading happens after that. During loading the server accepts only `ping` and `status` — every other command errors with `"Session is loading"`. Callers must poll `gdb-cli status -s <id>` until `state == "ready"` before heavy commands. `set_ready()` is invoked as the last GDB `-ex` command.

**Dynamic module loading inside GDB.** The server scripts use `importlib.util.spec_from_file_location(...)` rather than relative imports because GDB `source`s the top-level file directly — there's no package context. `GDB_CLI_SERVER_DIR` in the environment tells the server where its sibling `.py` files live. Preserve this pattern if you add new modules to `gdb_server/`.

**Safety level is server-authoritative.** `gdb_rpc_server.py:_dispatch()` overwrites any client-provided `safety_level` with the value from the session's meta. Do not rely on the client to enforce safety.

**GDB compatibility quirks called out in code:** GDB 12.x Guile pretty printers aren't thread-safe (workaround: `format_string(raw=True)`); embedded Python may be 3.6.8, so avoid f-strings-with-`=`, walrus, positional-only, etc. in `gdb_server/`.

## Repo conventions

- README exists in 13 languages (`README.md` + `README.<locale>.md`). If you touch a README, note which languages diverge and flag it — auto-sync isn't automated.
- Docstrings and inline comments are heavily in Chinese in this codebase; keep new comments in the language surrounding code uses unless changing wide swaths.
- `ISSUES.md` is a running log of known issues; check it before proposing "this looks broken" fixes.
- `skills/gdb-cli/` ships a Claude Code skill that consumes this CLI. Changes to command shape (flag names, JSON keys) may cascade into `skills/gdb-cli/SKILL.md`.

## Fork workflow (Steve's fork of Cerdore/gdb-cli)

This clone is a fork at `github.com/fordsfords/gdb-cli` with `upstream` pointing at `Cerdore/gdb-cli`. Branch layout:

- `main` — clean tool + the three fixes from the 2026-07-02 session. What anyone else cloning the fork sees. **Does not contain** `CLAUDE.md`, `contrib.md`, or the local skill modifications — those are deliberately absent to keep `main` upstreamable if we ever change our mind.
- `fordsfords_mods` — Steve's daily-driver branch. Adds `CLAUDE.md`, `contrib.md`, and the local `skills/gdb-cli/SKILL.md` edits on top of `main`. The `pipx install --editable .` currently points here; Claude Code sessions in this project run against this branch.
- `fix/launcher-path-quoting`, `fix/gdb-source-file-nameerror`, `fix/type-code-flt-typo` — single-commit branches sitting on your fork for upstream PRs. Not merged into `main`; `main` picked them up via `--no-ff` octopus merge (`ebb5134`). PRs to upstream have not been opened yet — see `contrib.md` (on `fordsfords_mods`) for the URLs and status.

**Reminder for future Claude sessions:** if Steve appears to be missing `CLAUDE.md` or `contrib.md`, check what branch is currently checked out — those files only exist on `fordsfords_mods`. The skill file `skills/gdb-cli/SKILL.md` is Cerdore's version on `main` and Steve's modified version on `fordsfords_mods`; the *active* skill Claude Code loads is at `~/.claude/skills/gdb-cli/SKILL.md`, which is a plain copy (not a symlink), decoupled from whatever branch is checked out. Save before pulling or merging into `fordsfords_mods`: commit any live `SKILL.md` changes to `skills/gdb-cli/` first, so git merges them, then copy the result back to live. Git can't protect the live copy, so pulling first and then copying overwrites unsaved live edits.
