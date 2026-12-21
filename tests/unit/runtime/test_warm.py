# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Runs the real dispatch script, client and warm process with a small fake charm."""

import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

import arrna

SOURCE = Path(arrna.__file__).parent
CHARM = """
import atexit, os, sys, time, threading
from arrna.juju.runtime import hooktools, warm

def hook():
    mode = os.environ["MODE"]
    print(mode, "leaked" if "LEAKED" in os.environ else "clean", sys.stdin.read())
    os.environ["LEAKED"] = "1"
    match mode:
        case "exit": sys.exit(7)
        case "text": sys.exit("bad thing")
        case "error": raise ValueError("boom")
        case "crash": os.kill(os.getpid(), 9)
        case "lost": hooktools.lost_a_write = lambda: True
        case "remember" | "remember-and-fail":
            hooktools._installed._remembered[("secret-get", "x")] = (0, b"kept", b"")
            if mode == "remember-and-fail":
                sys.exit(3)
        case "recall": print(hooktools._installed._remembered.get(("secret-get", "x")))
        case "late":
            atexit.register(print, "at exit")
            threading.Thread(target=lambda: (time.sleep(0.1), print("thread"))).start()
        case "slow":
            open("started", "w").close()
            time.sleep(1)
            open("finished", "w").close()

if address := os.environ.get(warm.ADDRESS):
    open("starts", "a").write("x")
    warm.serve(hook, address)
hook()
"""


class Charm:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        runtime = folder / "src" / "arrna"
        runtime.parent.mkdir()
        runtime.symlink_to(SOURCE)
        self.write(CHARM)
        plain = f"#!/bin/sh\nPYTHONPATH={SOURCE.parent} exec {sys.executable} src/charm.py\n"
        self._script("dispatch-plain", plain)
        self._script("dispatch", (SOURCE / "juju/runtime/dispatch").read_text())

    def _script(self, name: str, content: str) -> None:
        file = self.folder / name
        file.write_text(content)
        file.chmod(0o755)

    def write(self, code: str) -> None:
        (self.folder / "src" / "charm.py").write_text(code)

    def start(
        self, mode: str, script: str = "dispatch", hook: str = "hooks/update-status"
    ) -> subprocess.Popen[str]:
        return subprocess.Popen(
            [str(self.folder / script)],
            cwd=self.folder,
            env={
                "PATH": os.environ["PATH"],
                "MODE": mode,
                "JUJU_UNIT_NAME": "x/0",
                "JUJU_DISPATCH_PATH": hook,
            },
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def run(
        self, mode: str, script: str = "dispatch", hook: str = "hooks/update-status"
    ) -> tuple[int, str, str]:
        process = self.start(mode, script, hook)
        out, err = process.communicate("input", timeout=20)
        return process.returncode, out, err

    def warm(self) -> list[int]:
        """The warm process first, then a running hook."""
        found = []
        for entry in Path("/proc").glob("[0-9]*"):
            try:
                command = (entry / "cmdline").read_bytes()
                here = (entry / "cwd").readlink() == self.folder
            except OSError:
                continue
            if here and b"src/charm.py" in command:
                found.append(int(entry.name))
        return sorted(found)

    def starts(self) -> int:
        return len((self.folder / "starts").read_text())

    def wait_for(self, name: str) -> bool:
        for _ in range(150):
            if (self.folder / name).exists():
                return True
            time.sleep(0.02)
        return False


@pytest.fixture
def charm(tmp_path: Path) -> Iterator[Charm]:
    charm = Charm(tmp_path)
    yield charm
    for pid in charm.warm():
        os.kill(pid, signal.SIGKILL)


@pytest.mark.parametrize("mode", ["ok", "exit", "text", "late"])
def test_a_hook_behaves_as_without_the_runtime(charm: Charm, mode: str) -> None:
    plain = charm.run(mode, "dispatch-plain")

    assert charm.run(mode) == plain
    assert charm.run(mode) == plain
    assert charm.starts() == 1


def remembered(charm: Charm, hook: str = "hooks/update-status") -> bool:
    return "kept" in charm.run("recall", hook=hook)[1]


def test_a_hook_that_went_well_hands_its_secrets_to_the_next(charm: Charm) -> None:
    charm.run("remember")

    assert remembered(charm)
    assert remembered(charm)


def test_a_failed_hook_hands_nothing_on(charm: Charm) -> None:
    assert charm.run("remember-and-fail")[0] == 3

    assert not remembered(charm)


def test_a_hook_that_tells_of_a_change_starts_without_secrets(charm: Charm) -> None:
    charm.run("remember")

    assert not remembered(charm, "hooks/secret-changed")
    assert not remembered(charm)


def test_an_error_is_shown_and_fails_the_hook(charm: Charm) -> None:
    code, _, err = charm.run("error")

    assert code == 1
    assert "ValueError: boom" in err


def test_a_lost_write_fails_the_hook(charm: Charm) -> None:
    assert charm.run("lost")[0] == 1


def test_a_killed_warm_process_is_replaced(charm: Charm) -> None:
    charm.run("ok")
    [pid] = charm.warm()
    os.kill(pid, signal.SIGKILL)

    assert charm.run("ok") == (0, "ok clean input\n", "")
    assert charm.starts() == 2


def test_a_stuck_warm_process_is_replaced_and_never_runs_the_hook(charm: Charm) -> None:
    charm.run("ok")
    [pid] = charm.warm()
    os.kill(pid, signal.SIGSTOP)

    code, out, err = charm.run("ok")

    assert (code, out) == (0, "ok clean input\n")
    assert "stuck, replacing it" in err
    assert pid not in charm.warm()
    assert charm.starts() == 2


def test_a_crashed_hook_fails_and_the_next_one_works(charm: Charm) -> None:
    assert charm.run("crash")[0] == 128 + signal.SIGKILL
    assert charm.run("ok")[0] == 0
    assert charm.starts() == 1


def _start_slow_hook(charm: Charm) -> tuple[subprocess.Popen[str], int, int]:
    process = charm.start("slow")
    assert process.stdin
    process.stdin.close()
    assert charm.wait_for("started")
    parent, hook = charm.warm()
    return process, parent, hook


def test_a_hook_finishes_even_if_the_warm_process_dies(charm: Charm) -> None:
    process, parent, _ = _start_slow_hook(charm)

    os.kill(parent, signal.SIGKILL)

    assert process.wait(10) == 0
    assert (charm.folder / "finished").exists()


def test_a_hook_that_vanishes_is_not_repeated(charm: Charm) -> None:
    process, parent, hook = _start_slow_hook(charm)

    os.kill(parent, signal.SIGKILL)
    os.kill(hook, signal.SIGKILL)

    assert process.wait(10) == 1
    assert process.stderr
    assert "died during this hook" in process.stderr.read()
    assert charm.starts() == 1


def test_a_cancelled_hook_stops(charm: Charm) -> None:
    charm.write(CHARM.replace("time.sleep(1)", "time.sleep(4)"))
    process, _, hook = _start_slow_hook(charm)

    process.kill()
    process.wait(10)

    for _ in range(150):
        if not Path(f"/proc/{hook}").exists():
            break
        time.sleep(0.02)
    assert len(charm.warm()) == 1
    assert not (charm.folder / "finished").exists()


def test_without_a_warm_process_the_hook_runs_the_normal_way(charm: Charm) -> None:
    charm.write(CHARM.replace("warm.serve(hook, address)", "sys.exit(1)"))

    code, out, err = charm.run("ok")

    assert (code, out) == (0, "ok clean input\n")
    assert "running this hook the normal way" in err


def test_only_the_owner_can_reach_the_warm_process(charm: Charm) -> None:
    charm.run("ok")

    [address] = (charm.folder / ".arrna").glob("*.sock")
    assert address.stat().st_mode & 0o777 == 0o700
    assert address.parent.stat().st_mode & 0o777 == 0o700
