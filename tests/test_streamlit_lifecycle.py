"""Per-platform fakes for the port probe in `tests/_streamlit_lifecycle.py`.

The e2e harness force-kills whatever the probe says is LISTENing on its port, and
the pre-ship gate only ever runs it on Windows. Each platform's probe output is
recorded here and fed through the module's `subprocess` / `socket` / `sys`
references, so the macOS and Linux parsing and kill commands are checked without
a Mac or a Linux box and without spawning or killing a real process.
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from tests import _streamlit_lifecycle as lifecycle

PORT = 8786

# `netstat -ano -p TCP`: the port is a suffix of the local address column, the pid is last.
WIN32_NETSTAT = """
Active Connections

  Proto  Local Address          Foreign Address        State           PID
  TCP    0.0.0.0:8786           0.0.0.0:0              LISTENING       4120
  TCP    127.0.0.1:8786         0.0.0.0:0              LISTENING       4120
  TCP    192.168.1.20:8786      0.0.0.0:0              LISTENING       977
  TCP    127.0.0.1:8786         127.0.0.1:51544        ESTABLISHED     5000
  TCP    127.0.0.1:51544        127.0.0.1:8786         ESTABLISHED     6000
  TCP    127.0.0.1:18786        0.0.0.0:0              LISTENING       7000
  TCP    127.0.0.1:8787         0.0.0.0:0              LISTENING       8000
  TCP    127.0.0.1:8786         127.0.0.1:51600        TIME_WAIT       0
"""

# `lsof -ti tcp:<port> -sTCP:LISTEN`: one pid per line, nothing else.
DARWIN_LSOF = "501\n502\n"
LINUX_LSOF = "1312\n"

PROBE_OUTPUT = {
    "win32": (WIN32_NETSTAT, ["4120", "977"], ["netstat", "-ano", "-p", "TCP"]),
    "darwin": (DARWIN_LSOF, ["501", "502"], ["lsof", "-ti", f"tcp:{PORT}", "-sTCP:LISTEN"]),
    "linux": (LINUX_LSOF, ["1312"], ["lsof", "-ti", f"tcp:{PORT}", "-sTCP:LISTEN"]),
}

KILL_COMMAND = {
    "win32": ["taskkill", "/F", "/PID"],
    "darwin": ["kill", "-9"],
    "linux": ["kill", "-9"],
}

# What `connect_ex` returns on each platform when nothing listens on the port.
REFUSED = {"win32": 10061, "darwin": 61, "linux": 111}


def _fake_platform(
    monkeypatch: pytest.MonkeyPatch, platform: str, probe_stdout: str, returncode: int = 0
) -> list[list[str]]:
    """Point the module at `platform` with a recorded probe result; return the commands it runs."""
    commands: list[list[str]] = []

    def run(command: list[str], **_: Any) -> SimpleNamespace:
        commands.append(command)
        is_probe = command[0] in ("netstat", "lsof")
        return SimpleNamespace(stdout=probe_stdout if is_probe else "", returncode=returncode if is_probe else 0)

    monkeypatch.setattr(lifecycle, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(lifecycle, "subprocess", SimpleNamespace(run=run))
    return commands


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_listening_pids_reads_each_platforms_probe_output(
    monkeypatch: pytest.MonkeyPatch, platform: str
) -> None:
    stdout, expected, probe_command = PROBE_OUTPUT[platform]
    commands = _fake_platform(monkeypatch, platform, stdout)
    assert lifecycle._listening_pids(PORT) == expected
    assert commands == [probe_command]


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_kill_uses_each_platforms_command_for_every_listener(
    monkeypatch: pytest.MonkeyPatch, platform: str
) -> None:
    stdout, expected, probe_command = PROBE_OUTPUT[platform]
    commands = _fake_platform(monkeypatch, platform, stdout)
    lifecycle.kill_streamlit_on_port(PORT)
    assert commands == [probe_command, *([*KILL_COMMAND[platform], pid] for pid in expected)]


# A port with no listener: netstat prints only its header; lsof prints nothing and exits 1.
@pytest.mark.parametrize(
    ("platform", "stdout", "returncode"),
    [
        ("win32", "\nActive Connections\n\n  Proto  Local Address  Foreign Address  State  PID\n", 0),
        ("darwin", "", 1),
        ("linux", "", 1),
    ],
)
def test_no_listener_kills_nothing(
    monkeypatch: pytest.MonkeyPatch, platform: str, stdout: str, returncode: int
) -> None:
    commands = _fake_platform(monkeypatch, platform, stdout, returncode)
    lifecycle.kill_streamlit_on_port(PORT)
    assert commands == [PROBE_OUTPUT[platform][2]]


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_partial_lsof_scan_keeps_the_pids_it_printed(monkeypatch: pytest.MonkeyPatch, platform: str) -> None:
    """Unprivileged `lsof` can skip other users' processes and exit non-zero while still printing rows."""
    _fake_platform(monkeypatch, platform, "501\n", returncode=1)
    assert lifecycle._listening_pids(PORT) == ["501"]


def test_ensure_fresh_streamlit_fails_when_port_stays_bound(monkeypatch: pytest.MonkeyPatch) -> None:
    """An old server still on the port would answer the health check, so nothing is booted."""
    killed_ports: list[int] = []

    def popen(*_: object, **__: object) -> None:
        raise AssertionError("should not spawn Streamlit while the port is bound")

    monkeypatch.setattr(lifecycle, "port_is_in_use", lambda _: True)
    monkeypatch.setattr(lifecycle, "kill_streamlit_on_port", killed_ports.append)
    monkeypatch.setattr(lifecycle, "_wait_until", lambda predicate, timeout: False)
    monkeypatch.setattr(lifecycle, "subprocess", SimpleNamespace(Popen=popen))

    with pytest.raises(RuntimeError, match="still in use"):
        lifecycle.ensure_fresh_streamlit(PORT)

    assert killed_ports == [PORT]


class _FakeSocket:
    def __init__(self, result: int) -> None:
        self.result = result
        self.address: tuple[str, int] | None = None

    def __enter__(self) -> _FakeSocket:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def settimeout(self, _: float) -> None:
        return None

    def connect_ex(self, address: tuple[str, int]) -> int:
        self.address = address
        return self.result


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
@pytest.mark.parametrize("listening", [True, False])
def test_port_is_in_use_only_when_the_connect_succeeds(
    monkeypatch: pytest.MonkeyPatch, platform: str, listening: bool
) -> None:
    sock = _FakeSocket(0 if listening else REFUSED[platform])
    monkeypatch.setattr(
        lifecycle, "socket", SimpleNamespace(socket=lambda *_: sock, AF_INET=2, SOCK_STREAM=1)
    )
    assert lifecycle.port_is_in_use(PORT) is listening
    assert sock.address == ("127.0.0.1", PORT)
