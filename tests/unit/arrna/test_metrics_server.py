# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from http.client import HTTPConnection
from pathlib import Path

import pytest

from arrna import _metrics_server


@pytest.fixture
def server(tmp_path: Path) -> Iterator[HTTPConnection]:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    script = str(_metrics_server.__file__)
    process = subprocess.Popen([sys.executable, script, str(port), str(tmp_path / "m")])
    connection = HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        for _ in range(100):
            try:
                connection.connect()
                break
            except ConnectionRefusedError:
                time.sleep(0.05)
        yield connection
    finally:
        connection.close()
        process.terminate()
        process.wait()


def get(server: HTTPConnection, path: str) -> tuple[int, bytes]:
    server.request("GET", path)
    response = server.getresponse()
    return response.status, response.read()


def test_serves_the_current_file_and_nothing_else(server: HTTPConnection, tmp_path: Path) -> None:
    assert get(server, "/metrics")[0] == 503

    (tmp_path / "m").write_text("one 1\n")
    assert get(server, "/metrics") == (200, b"one 1\n")

    (tmp_path / "m").write_text("one 2\n")
    assert get(server, "/metrics") == (200, b"one 2\n")
    assert get(server, "/../m")[0] == 404
