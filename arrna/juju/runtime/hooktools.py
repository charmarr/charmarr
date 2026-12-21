# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Asks Juju directly instead of starting a hook tool process for every question.

A hook tool is a tiny program that passes its arguments to Juju's agent over a
socket. This does the same from within Python. It replaces `subprocess.run`,
because every version of `ops` ends up there, and only for known hook tools.
"""

import os
import socket
import subprocess
import sys
import threading
from collections.abc import Sequence
from typing import Any

from arrna.juju.runtime.gob import ProtocolError, Reader, request

_REMEMBERED = {"secret-get", "secret-info-get"}
_REPEATABLE = {
    *_REMEMBERED,
    "action-get",
    "config-get",
    "credential-get",
    "goal-state",
    "is-leader",
    "juju-log",  # Not a question, but a doubled line hurts nobody.
    "network-get",
    "opened-ports",
    "relation-get",
    "relation-ids",
    "relation-list",
    "relation-model-get",
    "resource-get",
    "secret-ids",
    "state-get",
    "status-get",
    "storage-get",
    "storage-list",
}
_WRITES = {
    "action-fail",
    "action-log",
    "action-set",
    "application-version-set",
    "close-port",
    "open-port",
    "relation-set",
    "secret-add",
    "secret-grant",
    "secret-remove",
    "secret-revoke",
    "secret-set",
    "state-delete",
    "state-set",
    "status-set",
    "storage-add",
}
_UNDERSTOOD = {
    "capture_output",
    "check",
    "encoding",
    "input",
    "stderr",
    "stdout",
    "text",
    "universal_newlines",
}

type _Answer = tuple[int, bytes, bytes]


class LostWriteError(RuntimeError):
    """Juju may or may not have done what was asked, so the hook has to fail."""


class _RefusedError(Exception):
    """Juju did not run the command."""


class _Connection:
    def __init__(self) -> None:
        if os.environ.get("JUJU_AGENT_SOCKET_NETWORK", "unix") != "unix":
            raise _RefusedError("not a Unix socket")
        address = os.environ["JUJU_AGENT_SOCKET_ADDRESS"]
        self._socket = socket.socket(socket.AF_UNIX)
        self._socket.settimeout(300)
        # Go writes the leading zero byte of an abstract address as @.
        self._socket.connect(f"\0{address[1:]}" if address.startswith("@") else address)
        self._reader = Reader(self._socket)
        self._number = 0

    def ask(self, command: str, args: Sequence[str], stdin: bytes | None) -> _Answer:
        self._number += 1
        context = os.environ["JUJU_CONTEXT_ID"]
        token = os.environ.get("JUJU_AGENT_TOKEN", "")
        body = [context, os.getcwd(), command, list(args), stdin is not None, stdin, token]
        self._socket.sendall(request(self._number, body))
        head = self._reader.value()
        if head.get("Seq") != self._number:
            raise ProtocolError("answer to another question")
        if error := head.get("Error"):
            raise _RefusedError(error)
        answer = self._reader.value()
        code, out, err = (answer.get(name) for name in ("Code", "Stdout", "Stderr"))
        return int(code or 0), bytes(out or b""), bytes(err or b"")


class HookTools:
    """Replaces `subprocess.run` for the length of one hook."""

    def __init__(self) -> None:
        self._real = subprocess.run
        self._connection: _Connection | None = None
        self._off = False
        self._remembered: dict[tuple[str, ...], _Answer] = {}
        self._lock = threading.RLock()
        self.lost = False

    def run(self, *positional: Any, **options: Any) -> subprocess.CompletedProcess[Any]:
        call = self._call(positional, options)
        answer = self._answer(call, options.get("input")) if call else None
        if answer is None:
            return self._real(*positional, **options)
        return _completed(positional[0], answer, options)

    def _call(self, positional: tuple[Any, ...], options: dict[str, Any]) -> list[str] | None:
        """Return the hook tool and its arguments, or None if this is something else."""
        if self._off or len(positional) != 1 or not options.keys() <= _UNDERSTOOD:
            return None
        command = positional[0]
        if not isinstance(command, list | tuple) or not command:
            return None
        if any(options.get(name) not in (None, subprocess.PIPE) for name in ("stdout", "stderr")):
            return None
        name = os.path.basename(str(command[0]))
        known = name in _REPEATABLE or name in _WRITES
        return (
            [name, *map(str, command[1:])] if known and "JUJU_CONTEXT_ID" in os.environ else None
        )

    def _answer(self, call: list[str], stdin: str | bytes | None) -> _Answer | None:
        """Return Juju's answer, or None if the real command has to be used."""
        with self._lock:
            name, key = call[0], tuple(call)
            if key in self._remembered:
                return self._remembered[key]
            if name.startswith("secret-") and (name not in _REMEMBERED or "--refresh" in call):
                self._remembered.clear()
            answer = self._ask(name, call[1:], stdin.encode() if isinstance(stdin, str) else stdin)
            if answer and answer[0] == 0 and name in _REMEMBERED:
                self._remembered[key] = answer
            return answer

    def _ask(self, name: str, args: list[str], stdin: bytes | None) -> _Answer | None:
        try:
            self._connection = self._connection or _Connection()
        except (OSError, KeyError, _RefusedError) as e:
            return self._switch_off(e)
        try:
            return self._connection.ask(name, args, stdin)
        except _RefusedError as e:
            return self._switch_off(e)
        except (OSError, ProtocolError) as e:
            self._switch_off(e)
            if name in _REPEATABLE:
                return None
            self.lost = True
            raise LostWriteError(f"No answer from Juju to {name}, failing the hook") from e

    def _switch_off(self, reason: Exception) -> None:
        self._off = True
        self._connection = None
        what = type(reason).__name__
        print(f"arrna: using the normal hook tools from here on ({what})", file=sys.stderr)


def _completed(
    command: Any, answer: _Answer, options: dict[str, Any]
) -> subprocess.CompletedProcess[Any]:
    code, *outputs = answer
    encoding = options.get("encoding")
    text = encoding or options.get("text") or options.get("universal_newlines")
    results: list[Any] = []
    for name, output in zip(("stdout", "stderr"), outputs, strict=True):
        if options.get("capture_output") or options.get(name) == subprocess.PIPE:
            results.append(output.decode(encoding or "utf-8") if text else output)
        else:
            stream = getattr(sys, name)
            stream.write(output.decode(errors="replace"))
            results.append(None)
    if options.get("check") and code:
        raise subprocess.CalledProcessError(code, command, *results)
    return subprocess.CompletedProcess(command, code, *results)


_installed: HookTools | None = None


def install() -> None:
    global _installed
    _installed = HookTools()
    subprocess.run = _installed.run  # type: ignore[assignment]


def lost_a_write() -> bool:
    """Whether the hook must fail, even if something swallowed the error."""
    return _installed is not None and _installed.lost
