# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""One qBittorrent charm in a fake cluster.

Only the outside is fake: qBittorrent's API, the Kubernetes API, and the commands
the charm runs in its containers. Tests assert what the charm leaves behind.
"""

import json
import os
import shutil
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import arrna.juju.ports
import certifi
import httpx
import pytest
from arrna.testing import FakeKube
from fakes import FakeQBittorrent, KubeApi, Network
from ops import testing

from charm import QBittorrentCharm

CHARM = Path(__file__).resolve().parents[2]
APP = "qbittorrent"
MODEL = "media"
ETC_GROUP = "root:x:0:\n"
ETC_PASSWD = "root:x:0:0:root:/root:/bin/sh\n"


class QBittorrent:
    """The charm, the outside world, and helpers to describe Juju's side."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.folders = {name: tmp_path / name for name in ("config", "etc")}
        for folder in self.folders.values():
            folder.mkdir()
        (self.folders["etc"] / "group").write_text(ETC_GROUP)
        (self.folders["etc"] / "passwd").write_text(ETC_PASSWD)

        self.qbittorrent = FakeQBittorrent(self.folders["config"])
        self.kube = KubeApi(FakeKube(), APP, MODEL)
        self.network = Network(
            {"localhost:8080": self.qbittorrent.handle, "kube.test": self.kube.handle}
        )
        monkeypatch.setattr(
            httpx.HTTPTransport, "handle_request", lambda _, request: self.network.handle(request)
        )
        self._answer_curl(monkeypatch)
        # Retries back off with real sleeps.
        monkeypatch.setattr(time, "sleep", lambda _: None)
        self._kube_config(tmp_path, monkeypatch)
        self.processes = self._record_processes(monkeypatch)
        # Kept between hooks, like the charm's folder on a real unit.
        charm = tmp_path / "charm"
        charm.mkdir()
        shutil.copy(CHARM / "charmcraft.yaml", charm)
        self.ctx = testing.Context(QBittorrentCharm, app_name=APP, charm_root=charm)

    def _answer_curl(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The charm posts to qBittorrent with `curl` in its container: the fake answers it."""
        run = arrna.juju.ports.PebbleExec.run

        def answer(self_: Any, container: str, command: Any, **kwargs: Any) -> Any:
            if command[0] == "curl":
                unit = self_._unit.get_container(container)
                return self.qbittorrent.curl(list(command), lambda path: unit.pull(path).read())
            return run(self_, container, command, **kwargs)

        monkeypatch.setattr(arrna.juju.ports.PebbleExec, "run", answer)

    def _kube_config(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """A service account like the one Kubernetes mounts into the charm container."""
        account = tmp_path / "serviceaccount"
        account.mkdir()
        (account / "token").write_text("token")
        shutil.copy(certifi.where(), account / "ca.crt")
        monkeypatch.setattr(arrna.juju.ports, "SERVICE_ACCOUNT", account)
        monkeypatch.setenv("KUBERNETES_SERVICE_HOST", "kube.test")
        monkeypatch.setenv("KUBERNETES_SERVICE_PORT", "443")

    def _record_processes(self, monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
        """Background processes are recorded, not started."""
        started: list[list[str]] = []

        class Recorded:
            # Above Linux's pid_max, so it is never alive.
            pid = 2**22 + 1

            def __init__(self, args: list[str], **_: Any) -> None:
                started.append([str(arg) for arg in args])

        monkeypatch.setattr(subprocess, "Popen", Recorded)
        return started

    # --- Juju's side

    def containers(self, *, can_connect: bool = True) -> set[testing.Container]:
        mount = testing.Mount
        qbittorrent = testing.Container(
            "qbittorrent",
            can_connect=can_connect,
            mounts={
                "config": mount(location="/config", source=self.folders["config"]),
                "etc": mount(location="/etc", source=self.folders["etc"]),
            },
            execs={testing.Exec(["chown"]), testing.Exec(["mkdir"])},
        )
        exporter = testing.Container("qbittorrent-exporter", can_connect=can_connect)
        return {qbittorrent, exporter}

    def state(self, *relations: testing.RelationBase, **changes: Any) -> testing.State:
        defaults: dict[str, Any] = {
            "leader": True,
            "containers": self.containers(),
            "relations": set(relations),
            "model": testing.Model(name=MODEL),
            "storages": {testing.Storage("config")},
        }
        return testing.State(**{**defaults, **changes})

    def run(self, event: Any, state: testing.State) -> testing.State:
        return self.ctx.run(event, state)

    def reconcile(self, state: testing.State) -> testing.State:
        """Run a hook. If it changed the pod, Kubernetes restarts it and Juju runs another."""
        for _ in range(3):
            state = self.run(self.ctx.on.config_changed(), state)
            if self.kube.pod_is_current():
                return state
            self.kube.restart_pod()
        raise AssertionError("The pod changes on every hook")

    # --- what the charm left behind

    @property
    def conf(self) -> Path:
        return self.folders["config"] / "qBittorrent" / "config" / "qBittorrent.conf"

    def commands(self, container: str) -> list[list[str]]:
        return [list(e.command) for e in self.ctx.exec_history.get(container, [])]

    def served_metrics(self) -> str:
        """What the charm's metrics server on port 9099 would answer. Its last argument is the file."""
        server = next(args for args in reversed(self.processes) if "9099" in args)
        return Path(server[-1]).read_text()


@pytest.fixture
def qbit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[QBittorrent]:
    charm = QBittorrent(tmp_path, monkeypatch)
    yield charm
    assert charm.network.unknown == []


# --- relations


def storage(
    pvc: str = "charmarr-shared", puid: int | None = None, pgid: int | None = None
) -> testing.Relation:
    # Pebble reports the real owner of the test's folders, and chown is faked, so the
    # storage user is whoever runs the tests. Otherwise /config never looks owned.
    puid = os.getuid() if puid is None else puid
    pgid = os.getgid() if pgid is None else pgid
    data = {"pvc_name": pvc, "mount_path": "/data", "puid": puid, "pgid": pgid}
    return testing.Relation(
        "media-storage", remote_app_name="storage", remote_app_data={"config": json.dumps(data)}
    )


def manager(kind: str = "radarr", name: str | None = None) -> testing.Relation:
    name = name or kind
    data = {"manager": kind, "instance_name": name}
    return testing.Relation(
        "download-client", remote_app_name=name, remote_app_data={"config": json.dumps(data)}
    )


def vpn(connected: bool = True) -> testing.Relation:
    data = {
        "gateway_dns_name": f"gluetun.{MODEL}.svc.cluster.local",
        "cluster_cidrs": "10.1.0.0/16,10.152.183.0/24",
        "cluster_dns_ip": "10.152.183.10",
        "vpn_connected": connected,
        "instance_name": "gluetun",
    }
    return testing.Relation(
        "vpn-gateway", remote_app_name="gluetun", remote_app_data={"config": json.dumps(data)}
    )


def published(state: testing.State, relation: testing.Relation) -> dict[str, Any]:
    return json.loads(state.get_relation(relation.id).local_app_data["config"])


def login(state: testing.State) -> dict[str, str]:
    secret = next(s for s in state.secrets if s.label == "credentials")
    return dict(secret.latest_content or secret.tracked_content)
