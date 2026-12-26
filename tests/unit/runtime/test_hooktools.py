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
# Every connection starts with `is-leader --format=json`, to check that Juju still answers
# the way this code reads it, so the recorded answers come second.
CHECK = TRUE


def second(recorded: bytes) -> bytes:
    """A recorded answer to the first call on a connection, as the answer to the second."""
    return recorded.replace(b"Main\x01\x01", b"Main\x01\x02", 1)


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
            # Each hook has its own connection, and an earlier one may still be open.
            threading.Thread(target=self._answer, args=(connection,), daemon=True).start()

    def _answer(self, connection: socket.socket) -> None:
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


def first(output: bytes) -> bytes:
    """What Juju sends for the first call on a connection: the types, then the answer."""
    return HEAD_TYPE + gob.struct(64, ["Jujuc.Main", 1]) + BODY_TYPE + gob.struct(65, [0, output])


def answer(number: int, output: bytes) -> bytes:
    """What Juju sends for call `number`, after it has described its types."""
    head = gob.struct(64, ["Jujuc.Main", number])
    return head + gob.struct(65, [0, output])


def test_answers_look_like_those_of_the_real_command(
    juju: Juju, tools: HookTools, started: list[list[str]]
) -> None:
    juju.answers = [CHECK, second(TRUE), NOT_FOUND.replace(b"Main\x01\x02", b"Main\x01\x03")]

    leader = tools.run(("/x/is-leader", "--format=json"), capture_output=True, encoding="utf-8")
    assert (leader.returncode, leader.stdout, leader.stderr) == (0, "true\n", "")
    with pytest.raises(subprocess.CalledProcessError) as error:
        tools.run(["relation-list", "-r", "99"], capture_output=True, check=True)
    assert error.value.returncode == 2
    assert error.value.stderr == (b'ERROR invalid value "99" for option -r: relation not found\n')

    assert started == []
    for part in (b"the-context", os.getcwd().encode(), b"is-leader", b"--format=json"):
        assert part in juju.questions[1]
    assert b"ContextId" not in juju.questions[1], "types are described only once"


def test_output_that_nobody_captures_is_passed_on(
    juju: Juju, tools: HookTools, capsys: pytest.CaptureFixture[str]
) -> None:
    juju.answers = [CHECK, second(TRUE)]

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

    juju.answers = [
        CHECK,
        answer(2, b"old"),
        answer(3, b""),
        answer(4, b"new"),
        answer(5, b"newer"),
    ]
    assert read() == read() == "old"
    tools.run(["secret-set", "x", "a=b"], capture_output=True)
    assert read() == "new"
    assert read("--refresh") == read("--refresh") == "newer"
    assert len(juju.questions) == 5


def secret(tools: HookTools, name: str = "x") -> str:
    return tools.run(["secret-get", name, "--refresh"], capture_output=True, text=True).stdout


def next_hook(earlier: HookTools, dispatch_path: str, later: float = 1.0) -> HookTools:
    """What the warm process does: the next hook starts from what the last one reported."""
    tools = HookTools()
    tools.keep(earlier.report())
    tools.begin(dispatch_path, now=later)
    return tools


def test_secrets_are_remembered_into_the_next_hook(juju: Juju, tools: HookTools) -> None:
    tools.begin("hooks/install", now=0.0)
    juju.answers = [CHECK, answer(2, b"x"), answer(3, b"y")]
    assert secret(tools) == "x"
    assert secret(tools, "y") == "y"

    later = next_hook(tools, "hooks/update-status")

    assert (secret(later), secret(later, "y")) == ("x", "y")
    assert len(juju.questions) == 3


@pytest.mark.parametrize(
    "hook",
    ["hooks/secret-changed", "hooks/config-changed", "hooks/download-client-relation-broken"],
)
def test_a_hook_that_tells_of_a_change_asks_again(juju: Juju, tools: HookTools, hook: str) -> None:
    tools.begin("hooks/install", now=0.0)
    juju.answers = [CHECK, answer(2, b"old"), CHECK, answer(2, b"new")]
    secret(tools)

    assert secret(next_hook(tools, hook)) == "new"


def test_secrets_are_asked_again_after_an_hour(juju: Juju, tools: HookTools) -> None:
    tools.begin("hooks/install", now=0.0)
    juju.answers = [CHECK, answer(2, b"old"), CHECK, answer(2, b"new")]
    secret(tools)

    later = next_hook(tools, "hooks/update-status", later=3601.0)
    assert secret(later) == "new"
    # Asking again starts a new hour.
    assert secret(next_hook(later, "hooks/update-status", later=3602.0)) == "new"
    assert len(juju.questions) == 4


def test_a_damaged_report_keeps_nothing(juju: Juju, tools: HookTools) -> None:
    tools.begin("hooks/install", now=0.0)
    juju.answers = [CHECK, answer(2, b"old"), CHECK, answer(2, b"new")]
    secret(tools)
    later = HookTools()

    later.keep(tools.report()[:-4])
    later.begin("hooks/update-status", now=1.0)

    assert secret(later) == "new"


@pytest.mark.parametrize(
    "bad",
    [
        HANGUP,
        b"\x05junk!",
        HEAD_TYPE + b"\1\0",
        TRUE[:-3],
        TRUE.replace(b"Stdout", b"StdOut"),
        first(b"yes\n"),
        REFUSED,
    ],
)
def test_a_question_without_an_answer_is_asked_by_the_real_command(
    juju: Juju, tools: HookTools, started: list[list[str]], bad: bytes
) -> None:
    juju.answers = [bad]

    tools.run(["relation-set", "a=b"])
    assert tools.run(["config-get"], capture_output=True).stdout == "from the real command"

    assert started == [["relation-set", "a=b"], ["config-get"]]
    assert len(juju.questions) == 1
    assert not tools.lost


def test_a_write_without_an_answer_is_never_repeated(
    juju: Juju, tools: HookTools, started: list[list[str]]
) -> None:
    juju.answers = [CHECK]

    with pytest.raises(LostWriteError, match="relation-set"):
        tools.run(["relation-set", "a=b"])

    assert started == []
    assert tools.lost


def test_a_refused_write_did_not_happen_and_uses_the_real_command(
    juju: Juju, tools: HookTools, started: list[list[str]]
) -> None:
    juju.answers = [CHECK, second(REFUSED)]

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
def test_a_lost_write_is_remembered_even_if_the_error_is_swallowed(juju: Juju) -> None:
    juju.answers = [CHECK]
    assert not hooktools.lost_a_write()
    with pytest.raises(LostWriteError):
        subprocess.run(["status-set", "active"])
    assert hooktools.lost_a_write()


@pytest.mark.usefixtures("installed")
def test_ops_3_calls_are_answered_by_the_agent(juju: Juju) -> None:
    juju.answers = [CHECK, answer(2, b'{"a": "b"}')]

    found = subprocess.run(
        ("secret-get", "--format=json", "--label", "x"),
        capture_output=True,
        check=True,
        encoding="utf-8",
        input=None,
    )

    assert found.stdout == '{"a": "b"}'
    assert b"secret-get" in juju.questions[1]
