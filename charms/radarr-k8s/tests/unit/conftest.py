# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""One Radarr charm in a fake cluster.

Only the outside is fake: Radarr's API, the Kubernetes API, and the commands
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
from fakes import FakeRadarr, KubeApi, Network
from ops import testing

from charm import RadarrCharm

CHARM = Path(__file__).resolve().parents[2]
APP = "radarr"
MODEL = "media"
RECYCLARR_TEMPLATE = """radarr:
  instance:
    base_url: Put your Radarr URL here
    api_key: Put your API key here
"""
ETC_GROUP = "root:x:0:\n"
ETC_PASSWD = "root:x:0:0:root:/root:/bin/sh\n"


class Radarr:
    """The charm, the outside world, and helpers to describe Juju's side."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.folders = {name: tmp_path / name for name in ("config", "etc", "recyclarr")}
        for folder in self.folders.values():
            folder.mkdir()
        (self.folders["etc"] / "group").write_text(ETC_GROUP)
        (self.folders["etc"] / "passwd").write_text(ETC_PASSWD)

        self.radarr = FakeRadarr(self.folders["config"])
        self.kube = KubeApi(FakeKube(), APP, MODEL)
        self.network = Network(
            {"localhost:7878": self.radarr.handle, "kube.test": self.kube.handle}
        )
        monkeypatch.setattr(
            httpx.HTTPTransport, "handle_request", lambda _, request: self.network.handle(request)
        )
        # Retries back off with real sleeps.
        monkeypatch.setattr(time, "sleep", lambda _: None)
        self._kube_config(tmp_path, monkeypatch)
        self.processes = self._record_processes(monkeypatch)
        # Kept between hooks, like the charm's folder on a real unit.
        charm = tmp_path / "charm"
        charm.mkdir()
        shutil.copy(CHARM / "charmcraft.yaml", charm)
        self.ctx = testing.Context(RadarrCharm, app_name=APP, charm_root=charm)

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
        radarr = testing.Container(
            "radarr",
            can_connect=can_connect,
            mounts={
                "config": mount(location="/config", source=self.folders["config"]),
                "etc": mount(location="/etc", source=self.folders["etc"]),
            },
            execs={testing.Exec(["chown"]), testing.Exec(["mkdir"])},
        )
        recyclarr = testing.Container(
            "recyclarr",
            can_connect=can_connect,
            mounts={"config": mount(location="/config", source=self.folders["recyclarr"])},
            execs={testing.Exec(["rm"]), testing.Exec(["/app/recyclarr/recyclarr"])},
        )
        scraparr = testing.Container("scraparr", can_connect=can_connect)
        return {radarr, recyclarr, scraparr}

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

    def config_xml(self) -> str:
        return (self.folders["config"] / "config.xml").read_text()

    def setting(self, name: str) -> str | None:
        return self.radarr._setting(name)

    def commands(self, container: str) -> list[list[str]]:
        return [list(e.command) for e in self.ctx.exec_history.get(container, [])]

    def served_metrics(self) -> str:
        """What the charm's metrics server on port 9099 would answer. Its last argument is the file."""
        server = next(args for args in reversed(self.processes) if "9099" in args)
        return Path(server[-1]).read_text()


@pytest.fixture
def radarr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Radarr]:
    charm = Radarr(tmp_path, monkeypatch)
    yield charm
    assert charm.network.unknown == []


# --- relations


# Use the test runner's uid/gid so the mock filesystem ownership matches what
# the EnsureOwner handler sees via Pebble's list_files (which stat()s the real
# tmp_path directories).  A mismatch would make EnsureOwner report changes on
# every engine pass, blocking the API phase and preventing Once effects like
# RecyclarrSync from ever being applied.
_UID = os.getuid()
_GID = os.getgid()


def storage(pvc: str = "charmarr-shared", puid: int = _UID, pgid: int = _GID) -> testing.Relation:
    data = {"pvc_name": pvc, "mount_path": "/data", "puid": puid, "pgid": pgid}
    return testing.Relation(
        "media-storage", remote_app_name="storage", remote_app_data={"config": json.dumps(data)}
    )


def qbittorrent(
    name: str = "qbittorrent", port: int = 8080
) -> tuple[testing.Relation, testing.Secret]:
    secret = testing.Secret({"username": "admin", "password": "hunter2"})
    data = {
        "api_url": f"http://{name}.{MODEL}.svc.cluster.local:{port}",
        "credentials_secret_id": secret.id,
        "client": "qbittorrent",
        "client_type": "torrent",
        "instance_name": name,
    }
    relation = testing.Relation(
        "download-client", remote_app_name=name, remote_app_data={"config": json.dumps(data)}
    )
    return relation, secret


def sabnzbd(name: str = "sabnzbd") -> tuple[testing.Relation, testing.Secret]:
    secret = testing.Secret({"api-key": "sabkey"})
    data = {
        "api_url": f"http://{name}.{MODEL}.svc.cluster.local:8080",
        "api_key_secret_id": secret.id,
        "client": "sabnzbd",
        "client_type": "usenet",
        "instance_name": name,
    }
    relation = testing.Relation(
        "download-client", remote_app_name=name, remote_app_data={"config": json.dumps(data)}
    )
    return relation, secret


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


def prowlarr() -> testing.Relation:
    data = {
        "api_url": "http://prowlarr:9696",
        "api_key_secret_id": "secret:x",
        "indexer": "prowlarr",
    }
    return testing.Relation(
        "media-indexer", remote_app_name="prowlarr", remote_app_data={"config": json.dumps(data)}
    )


def seerr() -> testing.Relation:
    data = {"requester": "seerr", "instance_name": "seerr"}
    return testing.Relation(
        "media-manager", remote_app_name="seerr", remote_app_data={"config": json.dumps(data)}
    )


def ingress(url: str = "http://10.0.0.1/media-radarr") -> testing.Relation:
    return testing.Relation(
        "ingress", remote_app_name="traefik", remote_app_data={"ingress": json.dumps({"url": url})}
    )


def published(state: testing.State, relation: testing.Relation) -> dict[str, Any]:
    return json.loads(state.get_relation(relation.id).local_app_data["config"])


def api_key(state: testing.State) -> str:
    secret = next(s for s in state.secrets if s.label == "api-key")
    return (secret.latest_content or secret.tracked_content)["api-key"]
