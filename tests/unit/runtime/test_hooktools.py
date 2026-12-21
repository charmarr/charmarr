# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import os
import socket
import subprocess
import threading
from pathlib import Path

import pytest

from arrna.juju.runtime import gob, hooktools
from arrna.juju.runtime.hooktools import HookTools, LostWriteError

# Recorded from Juju 3.6.28: the answers to `is-leader --format=json` and to
# `relation-list -r 99`, and the refusal of a wrong context ID.
HEAD_TYPE = bytes.fromhex(
    "397f03010108526573706f6e736501ff80000103010d536572766963654d6574686f64010c00010353657101"
    "060001054572726f72010c000000"
)
BODY_TYPE = bytes.fromhex(
    "39ff810301010c45786563526573706f6e736501ff820001030104436f646501040001065374646f7574010a"
    "000106537464657272010a000000"
)
TRUE = (
    HEAD_TYPE
    + bytes.fromhex("11ff80010a4a756a75632e4d61696e010100")
    + BODY_TYPE
    + bytes.fromhex("0aff820205747275650a00")
)
NOT_FOUND = bytes.fromhex(
    "11ff80010a4a756a75632e4d61696e01020042ff820104023b4552524f5220696e76616c69642076616c7565"
    "202239392220666f72206f7074696f6e202d723a2072656c6174696f6e206e6f7420666f756e640a00"
)
REFUSED = HEAD_TYPE + bytes.fromhex(
    "3dff80010a4a756a75632e4d61696e0101012a62616420726571756573743a2077726f6e6720636f6e746578"
    "742049443b20676f74202277726f6e67220039"
)
HANGUP = b""


class Juju:
    """Answers with prepared bytes. Without any left, it closes the connection."""

    def __init__(self, path: Path) -> None:
        self.answers: list[bytes] = []
        self.questions: list[bytes] = []
        self._listener = socket.socket(socket.AF_UNIX)
        self._listener.bind(str(path))
        self._listener.listen()
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            connection, _ = self._listener.accept()
            with connection:
                while question := connection.recv(1 << 20):
                    self.questions.append(question)
                    if not (answer := self.answers.pop(0) if self.answers else HANGUP):
                        break
                    connection.sendall(answer)
                    if not self.answers:
                        connection.shutdown(socket.SHUT_WR)


@pytest.fixture
def juju(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Juju:
    path = tmp_path / "agent.socket"
    monkeypatch.setenv("JUJU_AGENT_SOCKET_ADDRESS", str(path))
    monkeypatch.setenv("JUJU_CONTEXT_ID", "the-context")
    return Juju(path)


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """The commands that were started as real processes."""
    commands: list[list[str]] = []

    def run(command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        return subprocess.CompletedProcess(command, 0, "from the real command", "")

    monkeypatch.setattr(subprocess, "run", run)
    return commands


@pytest.fixture
def tools(juju: Juju, started: list[list[str]]) -> HookTools:
    return HookTools()


def answer(number: int, output: bytes) -> bytes:
    """What Juju sends for call `number`, after it has described its types."""
    head = gob.struct(64, ["Jujuc.Main", number])
    return head + gob.struct(65, [0, output])


def test_answers_look_like_those_of_the_real_command(
    juju: Juju, tools: HookTools, started: list[list[str]]
) -> None:
    juju.answers = [TRUE, NOT_FOUND]

    leader = tools.run(("/x/is-leader", "--format=json"), capture_output=True, encoding="utf-8")
    assert (leader.returncode, leader.stdout, leader.stderr) == (0, "true\n", "")
    with pytest.raises(subprocess.CalledProcessError) as error:
        tools.run(["relation-list", "-r", "99"], capture_output=True, check=True)
    assert error.value.returncode == 2
    assert error.value.stderr == (b'ERROR invalid value "99" for option -r: relation not found\n')

    assert started == []
    for part in (b"the-context", os.getcwd().encode(), b"is-leader", b"--format=json"):
        assert part in juju.questions[0]
    assert b"ContextId" not in juju.questions[1], "types are described only once"


def test_output_that_nobody_captures_is_passed_on(
    juju: Juju, tools: HookTools, capsys: pytest.CaptureFixture[str]
) -> None:
    juju.answers = [TRUE]

    assert tools.run(["is-leader"], input="x").stdout is None
    assert capsys.readouterr().out == "true\n"


@pytest.mark.parametrize(
    ("command", "options"),
    [
        (["ls"], {}),
        (["is-leader"], {"cwd": "/"}),
        (["is-leader"], {"stdout": 5}),
        ("is-leader", {}),
    ],
)
def test_everything_else_starts_a_process(
    juju: Juju,
    tools: HookTools,
    started: list[list[str]],
    command: list[str],
    options: dict[str, object],
) -> None:
    tools.run(command, **options)

    assert started == [command]
    assert juju.questions == []


def test_a_secret_is_read_once_until_something_changes_it(juju: Juju, tools: HookTools) -> None:
    def read(*extra: str) -> str:
        return tools.run(["secret-get", "x", *extra], capture_output=True, text=True).stdout

    juju.answers = [TRUE, answer(2, b"set"), answer(3, b"new"), answer(4, b"newer")]
    assert read() == read() == "true\n"
    tools.run(["secret-set", "x", "a=b"], capture_output=True)
    assert read() == "new"
    assert read("--refresh") == read("--refresh") == "newer"
    assert len(juju.questions) == 4


@pytest.mark.parametrize("bad", [HANGUP, b"\x05junk!", HEAD_TYPE + b"\1\0", TRUE[:-3]])
def test_a_question_without_an_answer_is_asked_by_the_real_command(
    juju: Juju, tools: HookTools, started: list[list[str]], bad: bytes
) -> None:
    juju.answers = [bad]

    assert tools.run(["config-get"], capture_output=True).stdout == "from the real command"
    tools.run(["relation-set", "a=b"])

    assert started == [["config-get"], ["relation-set", "a=b"]]
    assert len(juju.questions) == 1
    assert not tools.lost


def test_a_write_without_an_answer_is_never_repeated(
    juju: Juju, tools: HookTools, started: list[list[str]]
) -> None:
    with pytest.raises(LostWriteError, match="relation-set"):
        tools.run(["relation-set", "a=b"])

    assert started == []
    assert tools.lost


def test_a_refused_write_did_not_happen_and_uses_the_real_command(
    juju: Juju, tools: HookTools, started: list[list[str]]
) -> None:
    juju.answers = [REFUSED]

    tools.run(["relation-set", "a=b"])

    assert started == [["relation-set", "a=b"]]
    assert not tools.lost


@pytest.mark.parametrize(
    ("name", "value"),
    [("JUJU_AGENT_SOCKET_ADDRESS", "@nobody"), ("JUJU_AGENT_SOCKET_NETWORK", "tcp")],
)
def test_an_unreachable_agent_uses_the_real_command(
    juju: Juju,
    tools: HookTools,
    started: list[list[str]],
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    value: str,
) -> None:
    monkeypatch.setenv(name, value)

    tools.run(["relation-set", "a=b"])

    assert started == [["relation-set", "a=b"]]


@pytest.fixture
def installed(juju: Juju, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess, "run", subprocess.run)
    monkeypatch.setattr(hooktools, "_installed", None)
    hooktools.install()


@pytest.mark.usefixtures("installed")
def test_a_lost_write_is_remembered_even_if_the_error_is_swallowed() -> None:
    assert not hooktools.lost_a_write()
    with pytest.raises(LostWriteError):
        subprocess.run(["status-set", "active"])
    assert hooktools.lost_a_write()
