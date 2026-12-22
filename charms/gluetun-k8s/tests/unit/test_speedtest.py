# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import json
from pathlib import Path
from typing import Any

import pytest
from conftest import NORDVPN, Charm
from ops import testing

import _speedtest

BINARY = "/tmp/librespeed-cli"
RESULT = [
    {
        "server": {"name": "Amsterdam (Clouvider)", "url": "https://ams.example/backend"},
        "client": {"ip": "203.0.113.7"},
        "bytes_sent": 35061760,
        "bytes_received": 345601560,
        "ping": 22.36,
        "jitter": 1.49,
        "upload": 50.07,
        "download": 493.45,
    }
]


def speedtest(
    charm: Charm,
    tmp_path: Path,
    stdout: str = json.dumps(RESULT),
    *,
    binary: bool = True,
    return_code: int = 0,
    params: dict[str, Any] | None = None,
    **changes: Any,
) -> dict[str, Any]:
    """Run the action in a deployed charm, with librespeed-cli answering `stdout`."""
    state = charm.deploy(charm.state(NORDVPN, **changes))
    folder = tmp_path / "gluetun-tmp"
    folder.mkdir()
    if binary:
        (folder / "librespeed-cli").write_text("installed")
    gluetun = testing.Container(
        "gluetun",
        can_connect=True,
        layers=state.get_container("gluetun").layers,
        mounts={"tmp": testing.Mount(location="/tmp", source=folder)},
        execs={testing.Exec([BINARY], return_code=return_code, stdout=stdout, stderr="refused")},
    )
    exporter = testing.Container("gluetun-exporter", can_connect=True)
    charm.run(
        charm.ctx.on.action("speedtest", params=params or {}),
        charm.state(NORDVPN, containers={gluetun, exporter}, **changes),
    )
    assert charm.ctx.action_results is not None
    return charm.ctx.action_results


def failure(charm: Charm, tmp_path: Path, **kwargs: Any) -> str:
    with pytest.raises(testing.ActionFailed) as failed:
        speedtest(charm, tmp_path, **kwargs)
    return failed.value.message


def test_reports_the_speed_through_the_tunnel(charm: Charm, tmp_path: Path) -> None:
    results = speedtest(charm, tmp_path)

    assert results == {
        "download-mbps": 493.45,
        "upload-mbps": 50.07,
        "ping-ms": 22.36,
        "jitter-ms": 1.49,
        "bytes-sent": 35061760,
        "bytes-received": 345601560,
        "server-name": "Amsterdam (Clouvider)",
        "server-url": "https://ams.example/backend",
    }
    command = charm.ctx.exec_history["gluetun"][0].command
    assert command == [BINARY, "--json", "--no-icmp", "--duration", "15", "--timeout", "30"]


def test_uses_the_server_asked_for(charm: Charm, tmp_path: Path) -> None:
    speedtest(charm, tmp_path, params={"server-id": 42, "duration": 5})

    command = charm.ctx.exec_history["gluetun"][0].command
    assert command[-6:] == ["--duration", "5", "--timeout", "30", "--server", "42"]


def test_installs_librespeed_once(
    charm: Charm, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "librespeed-cli"
    source.write_bytes(b"librespeed")
    monkeypatch.setattr(_speedtest, "LIBRESPEED_BINARY_SRC", source)

    speedtest(charm, tmp_path, binary=False)

    assert (tmp_path / "gluetun-tmp" / "librespeed-cli").read_bytes() == b"librespeed"


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"return_code": 1}, "librespeed-cli failed (exit 1): refused"),
        ({"stdout": "not json"}, "Failed to parse librespeed-cli output"),
        ({"stdout": "[]"}, "Failed to parse librespeed-cli output"),
        ({"leader": False}, "Run on the leader unit"),
    ],
)
def test_fails_with_the_reason(
    charm: Charm, tmp_path: Path, kwargs: dict[str, Any], message: str
) -> None:
    assert failure(charm, tmp_path, **kwargs).startswith(message)


def test_refuses_while_the_vpn_is_down(charm: Charm, tmp_path: Path) -> None:
    charm.gluetun.running = charm.gluetun.tunnel_up = False

    assert failure(charm, tmp_path).startswith("VPN is not connected")
