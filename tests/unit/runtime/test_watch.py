# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Runs the real watcher script. Only the wake command is a fake."""

import http.server
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from arrna.effects import CommandProbe, HttpProbe, Watch
from arrna.handlers import watch
from arrna.testing import FakeProcess, FakeServices


class Watcher:
    def __init__(self, log: Path) -> None:
        self._log = log
        self._running: list[subprocess.Popen[bytes]] = []

    def start(self, effect: Watch) -> None:
        process = FakeProcess()
        process.wake_command = ("sh", "-c", f'echo "$1 $2" >> {self._log}', "-", "two words", "$x")  # type: ignore[assignment]
        watch(effect, FakeServices(), process)
        [command] = process.commands.values()
        self._running.append(subprocess.Popen(command))

    def wakes(self) -> int:
        return len(self._log.read_text().splitlines()) if self._log.exists() else 0

    def wait_for(self, wakes: int) -> bool:
        return _eventually(lambda: self.wakes() == wakes)

    def stop(self) -> None:
        for process in self._running:
            process.kill()
            process.wait()


def _eventually(condition: Callable[[], bool]) -> bool:
    for _ in range(80):
        if condition():
            return True
        time.sleep(0.05)
    return False


@pytest.fixture
def watcher(tmp_path: Path) -> Iterator[Watcher]:
    watcher = Watcher(tmp_path / "wakes")
    yield watcher
    watcher.stop()


class Quiet(http.server.BaseHTTPRequestHandler):
    status = 200

    def do_GET(self) -> None:
        self.send_response(self.status)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None: ...


class App:
    def __init__(self, port: int = 0) -> None:
        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Quiet)
        self.port = self._server.server_port
        threading.Thread(target=self._server.serve_forever, args=(0.01,), daemon=True).start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()


def test_wakes_only_when_the_answer_changes(watcher: Watcher, tmp_path: Path) -> None:
    flag = tmp_path / "flag with space"
    watcher.start(Watch(name="flag", probe=CommandProbe(command=("test", "-e", str(flag)))))
    assert watcher.wait_for(1), "the first answer counts"

    time.sleep(1.5)
    assert watcher.wakes() == 1

    flag.touch()
    assert watcher.wait_for(2)
    flag.unlink()
    assert watcher.wait_for(3)
    assert (tmp_path / "wakes").read_text().splitlines()[0] == "two words $x"


def test_notices_an_app_that_restarts_between_two_tests(watcher: Watcher) -> None:
    app = App()
    watcher.start(Watch(name="web", probe=HttpProbe(port=app.port)))
    assert watcher.wait_for(1)

    time.sleep(0.2)
    app.stop()
    app = App(app.port)
    assert watcher.wait_for(2)

    app.stop()
    assert watcher.wait_for(3)


def test_an_error_page_is_not_an_answer(watcher: Watcher, monkeypatch: pytest.MonkeyPatch) -> None:
    app = App()
    watcher.start(Watch(name="web", probe=HttpProbe(port=app.port)))
    assert watcher.wait_for(1)

    monkeypatch.setattr(Quiet, "status", 503)

    assert watcher.wait_for(2)
    app.stop()


def test_runs_in_the_workload_or_next_to_the_charm() -> None:
    services, process = FakeServices(), FakeProcess()
    probe = HttpProbe(port=80)

    assert watch(Watch(name="a", probe=probe, container="web"), services, process)
    assert not watch(Watch(name="a", probe=probe, container="web"), services, process)
    assert watch(Watch(name="b", probe=probe, container="web"), services, process)
    assert list(services.plans["web"]["services"]) == ["a-watch", "b-watch"]
    assert process.commands == {}

    assert watch(Watch(name="a", probe=probe), services, process)
    assert not watch(Watch(name="a", probe=probe), services, process)
    assert watch(Watch(name="a", probe=probe, restart_on=("new",)), services, process)
    assert list(process.commands) == ["a-watch"]
