# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Hands one hook to the warm process, and starts that process if there is none.

Runs for every hook before anything is loaded, so it only imports what is built in.
"""

import _socket
import os
import sys

FOLDER = ".arrna"
PLAIN = "./dispatch-plain"
PATIENCE = 5.0  # Seconds. A healthy process answers in under a millisecond.
SIGKILL = 9


def main(charm_dir: str, build: str) -> int:
    os.chdir(charm_dir)
    # A relative path, because socket paths are limited to about 100 characters.
    # New code has a new build ID, so it never meets an old process.
    address = f"{FOLDER}/{build}.sock"
    connection = _connect(address)
    if connection is None and _start(address):
        connection = _connect(address)
    if connection is None:
        _say("the warm process did not start, running this hook the normal way")
        os.execv(PLAIN, [PLAIN])
    try:
        code = _hand_over(connection)
    except OSError:
        code = b""
    if not code:
        # It may have done half the work. Juju retries, and that is safe. Repeating it here is not.
        _say("the warm process died during this hook")
        return 1
    return code[0]


def _connect(address: str) -> "_socket.socket | None":
    """Return a connection to a warm process that is ready for a hook.

    It gets the hook only after it said so. A stuck process that recovers later
    then has nothing to run, so the hook cannot run twice.
    """
    connection = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
    connection.settimeout(PATIENCE)
    try:
        connection.connect(address)
        if not connection.recv(1):
            return None
    except TimeoutError:
        _say("the warm process is stuck, replacing it")
        _kill_other_end(connection)
        return None
    except OSError:
        return None
    connection.settimeout(None)
    return connection


def _kill_other_end(connection: "_socket.socket") -> None:
    try:
        owner = connection.getsockopt(_socket.SOL_SOCKET, _socket.SO_PEERCRED, 12)
        os.kill(int.from_bytes(owner[:4], sys.byteorder), SIGKILL)
    except OSError:
        pass


def _start(address: str) -> bool:
    """Start the warm process and wait until it accepts hooks, or has failed."""
    os.makedirs(FOLDER, mode=0o700, exist_ok=True)
    ready, announce = os.pipe()
    if os.fork() == 0:
        try:
            _become_warm(address, announce)
        finally:
            os._exit(1)
    os.close(announce)
    return os.read(ready, 1) != b""


def _become_warm(address: str, announce: int) -> None:
    # Its own session and no shared pipes, otherwise Juju waits for it to end the hook.
    os.setsid()
    nothing = os.open("/dev/null", os.O_RDWR)
    log = os.open(f"{FOLDER}/warm.log", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    for target, source in enumerate((nothing, log, log)):
        os.dup2(source, target)
    os.set_inheritable(announce, True)
    # It outlives this hook, so it must not know anything about it.
    environment = {k: v for k, v in os.environ.items() if not k.startswith("JUJU_")}
    environment["ARRNA_WARM"] = f"{announce}:{address}"
    os.execve(PLAIN, [PLAIN], environment)


def _hand_over(connection: "_socket.socket") -> bytes:
    environment = b"\0".join(k + b"=" + v for k, v in os.environb.items())
    streams = b"".join(fd.to_bytes(4, sys.byteorder) for fd in (0, 1, 2))
    rights = [(_socket.SOL_SOCKET, _socket.SCM_RIGHTS, streams)]
    connection.sendmsg([len(environment).to_bytes(4, "big")], rights)
    connection.sendall(environment)
    return connection.recv(1)


def _say(text: str) -> None:
    os.write(2, f"arrna: {text}\n".encode())


if __name__ == "__main__":
    os._exit(main(sys.argv[1], sys.argv[2]))
