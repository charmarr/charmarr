# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The warm process. It has loaded the charm already and forks once per hook.

The parent only imports. It never asks Juju anything and starts no threads, so
nothing can leak from one hook into the next, except remembered secrets: a hook
that went well hands them back, so the next one need not ask Juju again.
"""

import atexit
import gc
import os
import select
import signal
import socket
import sys
import threading
from collections.abc import Callable
from contextlib import suppress
from typing import NoReturn

from arrna.juju.runtime import hooktools

ADDRESS = "ARRNA_WARM"
# Set by the normal dispatch, so the hook's own environment lacks them.
_FROM_DISPATCH = ("PYTHONPATH", "LD_LIBRARY_PATH")


def serve(main: Callable[[], None], address: str) -> NoReturn:
    """Run `main` in a fresh fork for each hook that `client.py` hands over."""
    announce, _, path = address.partition(":")
    del os.environ[ADDRESS]
    kept = {name: os.environ[name] for name in _FROM_DISPATCH if name in os.environ}
    hooktools.install()

    listener = socket.socket(socket.AF_UNIX)
    if os.path.exists(path):
        os.unlink(path)
    usual = os.umask(0o077)
    listener.bind(path)
    os.umask(usual)
    listener.listen()

    # Keeps the collector from touching, and so copying, memory shared with the forks.
    gc.collect()
    gc.freeze()
    os.write(int(announce), b"1")
    os.close(int(announce))
    while True:
        connection, _ = listener.accept()
        with connection:
            hook = _receive(connection)
            if hook is None:
                continue
            environment, streams = hook
            # Only the child holds the writing end, so reading ends when the child does.
            exited, alive = os.pipe()
            told, tell = os.pipe()
            child = os.fork()
            if child == 0:
                listener.close()
                os.close(exited)
                os.close(told)
                _run(main, connection, {**environment, **kept}, streams, tell)
            for fd in (alive, tell, *streams):
                os.close(fd)
            _wait(child, exited, connection)
            os.close(exited)
            _hear(told)


def _receive(connection: socket.socket) -> tuple[dict[str, str], list[int]] | None:
    try:
        connection.sendall(b"1")  # Ready. Without this, the client looks for another way.
        size, streams, _, _ = socket.recv_fds(connection, 4, 3)
        with connection.makefile("rb") as stream:
            wanted = int.from_bytes(size, "big")
            data = stream.read(wanted)
    except OSError:
        return None
    if len(data) != wanted or len(streams) != 3:
        for fd in streams:
            os.close(fd)
        return None
    pairs = (os.fsdecode(entry).partition("=") for entry in data.split(b"\0"))
    return {name: value for name, _, value in pairs}, streams


def _wait(child: int, exited: int, connection: socket.socket) -> None:
    """Wait for the hook. If its client is gone, Juju cancelled it, so stop it as well."""
    poll = select.poll()
    poll.register(exited, select.POLLIN)
    poll.register(connection, select.POLLIN)
    if exited not in dict(poll.poll()):
        # The client also leaves when it has its answer. Give the child time to leave too.
        poll.unregister(connection)
        if not poll.poll(1000):
            os.killpg(child, signal.SIGTERM)
    _, status = os.waitpid(child, 0)
    if os.WIFSIGNALED(status):
        _answer(connection, 128 + os.WTERMSIG(status))


def _hear(told: int) -> None:
    """Keep what the hook remembered, if it said anything. The child has left."""
    with os.fdopen(told, "rb") as stream:
        report = stream.read()
    if report:
        hooktools.keep(report)


def _tell(tell: int) -> None:
    # Never blocks: a report too big for the pipe arrives cut short and is dropped.
    with suppress(OSError):
        os.set_blocking(tell, False)
        if report := hooktools.report():
            os.write(tell, report)


def _answer(connection: socket.socket, code: int) -> None:
    # If the client is gone, nobody is waiting.
    with suppress(OSError):
        connection.sendall(bytes([code & 255]))


def _run(
    main: Callable[[], None],
    connection: socket.socket,
    environment: dict[str, str],
    streams: list[int],
    tell: int,
) -> NoReturn:
    """Be the hook. Reports its own result, so it can finish even if the parent dies."""
    code = 1
    try:
        os.setpgid(0, 0)
        os.environ.clear()
        os.environ.update(environment)
        for target, stream in enumerate(streams):
            os.dup2(stream, target)
            os.close(stream)
        hooktools.begin()
        code = _exit_code(main)
        # A failed hook's secret writes are undone by Juju, so what the parent has stays right.
        if code == 0:
            _tell(tell)
    finally:
        _answer(connection, code)
        os._exit(code)


def _exit_code(main: Callable[[], None]) -> int:
    """Do what Python does around a script, except for the slow cleanup of its memory."""
    code = 0
    try:
        main()
    except SystemExit as e:
        if isinstance(e.code, str):
            print(e.code, file=sys.stderr)
        code = e.code if isinstance(e.code, int) else int(e.code is not None)
    except BaseException:
        sys.excepthook(*sys.exc_info())  # type: ignore[arg-type]
        code = 1
    threading._shutdown()  # type: ignore[attr-defined]
    atexit._run_exitfuncs()  # pyright: ignore[reportPrivateUsage]
    for stream in (sys.stdout, sys.stderr):
        stream.flush()
    return code or int(hooktools.lost_a_write())
