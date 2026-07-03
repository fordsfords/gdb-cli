"""Regression tests for launcher command-line construction.

Guards against the class of bug where paths passed to GDB filename commands
(source / file / core-file / directory / set sysroot / target ...) get
wrapped in shell-style quotes that GDB then interprets as literal filename
characters.
"""

import json

import pytest

from gdb_cli import launcher
from gdb_cli.launcher import (
    GDBLauncherError,
    _build_server_commands,
    _gdb_filename_arg,
    _python_str_literal,
)
from gdb_cli.session import SessionMeta


def test_filename_arg_returns_path_unquoted():
    assert _gdb_filename_arg("/tmp/foo.py") == "/tmp/foo.py"


def test_filename_arg_rejects_null_byte():
    with pytest.raises(GDBLauncherError):
        _gdb_filename_arg("/tmp/foo\x00.py")


def test_filename_arg_rejects_newline():
    with pytest.raises(GDBLauncherError):
        _gdb_filename_arg("/tmp/foo\n.py")


def test_python_str_literal_is_valid_python():
    for s in ["/tmp/foo", "path with spaces", "quote'inside", 'double"inside', "bs\\ash"]:
        lit = _python_str_literal(s)
        assert eval(lit) == s  # noqa: S307 — literal we just produced


def test_source_command_has_no_wrapping_quotes(tmp_path, monkeypatch):
    """The exact regression: `source` must not receive `'/path/to/script.py'`
    because GDB will try to open a file literally named `'…'` and fail."""
    monkeypatch.setattr(
        launcher, "GDB_SERVER_SCRIPT", tmp_path / "gdb_rpc_server.py"
    )
    session = SessionMeta(
        session_id="deadbeef",
        mode="core",
        binary="/bin/ls",
        core="/tmp/core",
        sock_path=str(tmp_path / "gdb.sock"),
    )

    cmds = _build_server_commands(session)
    source_cmd = next(c for c in cmds if c.startswith("source "))
    path = source_cmd[len("source "):]

    assert not path.startswith("'"), (
        f"source path is wrapped in quotes; GDB will read them as part of "
        f"the filename: {source_cmd!r}"
    )
    assert path == str(tmp_path / "gdb_rpc_server.py")


def test_server_bootstrap_embeds_valid_python_literals(tmp_path, monkeypatch):
    """The `python ...` -ex commands must contain code the embedded
    interpreter can actually eval — including when paths contain characters
    like apostrophes or spaces."""
    monkeypatch.setattr(
        launcher, "GDB_SERVER_SCRIPT", tmp_path / "srv.py"
    )
    weird_sock = str(tmp_path / "it's a socket.sock")
    session = SessionMeta(
        session_id="abc12345",
        mode="core",
        binary="/bin/ls",
        core="/tmp/core",
        sock_path=weird_sock,
    )

    cmds = _build_server_commands(session)

    # Each `python ...` command should have a body that parses as Python.
    import ast
    for cmd in cmds:
        if cmd.startswith("python "):
            body = cmd[len("python "):]
            ast.parse(body)  # raises SyntaxError if we broke it

    # And the SESSION_META body must actually round-trip the JSON.
    meta_cmd = next(
        c for c in cmds if "GDB_CLI_SESSION_META" in c
    )
    rhs = meta_cmd.split("= ", 1)[1]
    round_tripped = json.loads(eval(rhs))  # noqa: S307
    assert round_tripped["sock_path"] == weird_sock
