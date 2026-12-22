# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""One storage charm in a fake cluster.

Only the outside is fake: the Kubernetes API, with the controllers that bind
claims and run Jobs, and the clock. Tests assert what the charm leaves behind.
"""

import json
import shutil
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from arrna.testing import FakeKube
from fakes import Clock, KubeApi, Network
from ops import testing

from charm import CharmarrStorageCharm

CHARM = Path(__file__).resolve().parents[2]
APP = "charmarr-storage"
MODEL = "media"
PVC = "charmarr-shared-media"
PV = "charmarr-shared-media-pv"

STORAGE_CLASS = {"backend-type": "storage-class", "storage-class": "fast", "size": "100Gi"}
NATIVE_NFS = {"backend-type": "native-nfs", "nfs-server": "10.0.0.5", "nfs-path": "/media"}
HOSTPATH = {"backend-type": "hostpath", "hostpath": "/srv/media"}


class Storage:
    """The charm, the outside world, and helpers to describe Juju's side."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.clock = Clock()
        monkeypatch.setattr(time, "sleep", self.clock.sleep)
        monkeypatch.setattr(time, "monotonic", lambda: self.clock.now)
        monkeypatch.setattr(time, "time", lambda: self.clock.now)
        self.kube = KubeApi(FakeKube(), MODEL, self.clock)
        self.network = Network({"kube.test": self.kube.handle})
        monkeypatch.setattr(
            httpx.HTTPTransport, "handle_request", lambda _, request: self.network.handle(request)
        )
        self._kube_config(tmp_path, monkeypatch)
        self.processes = self._record_processes(monkeypatch)
        # Kept between hooks, like the charm's folder on a real unit.
        charm = tmp_path / "charm"
        charm.mkdir()
        shutil.copy(CHARM / "charmcraft.yaml", charm)
        self.ctx = testing.Context(CharmarrStorageCharm, app_name=APP, charm_root=charm)

    def _kube_config(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        config = {
            "apiVersion": "v1",
            "kind": "Config",
            "clusters": [
                {
                    "name": "c",
                    "cluster": {"server": "https://kube.test", "insecure-skip-tls-verify": True},
                }
            ],
            "users": [{"name": "u", "user": {"token": "token"}}],
            "contexts": [
                {"name": "x", "context": {"cluster": "c", "user": "u", "namespace": MODEL}}
            ],
            "current-context": "x",
        }
        path = tmp_path / "kubeconfig"
        path.write_text(json.dumps(config))
        monkeypatch.setenv("KUBECONFIG", str(path))
        monkeypatch.delenv("KUBERNETES_SERVICE_HOST", raising=False)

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

    def state(
        self, config: dict[str, Any], *relations: testing.RelationBase, **changes: Any
    ) -> testing.State:
        defaults: dict[str, Any] = {
            "leader": True,
            "config": config,
            "relations": set(relations),
            "model": testing.Model(name=MODEL),
        }
        return testing.State(**{**defaults, **changes})

    def run(self, event: Any, state: testing.State) -> testing.State:
        return self.ctx.run(event, state)

    def reconcile(self, state: testing.State) -> testing.State:
        """Run hooks until one changes nothing in Kubernetes, as Juju does when the charm asks."""
        for _ in range(4):
            writes = len(self.kube.writes)
            state = self.run(self.ctx.on.config_changed(), state)
            if len(self.kube.writes) == writes:
                return state
        raise AssertionError("The charm changes Kubernetes on every hook")

    def remove(self, state: testing.State) -> testing.State:
        return self.run(self.ctx.on.remove(), state)

    # --- what the charm left behind

    def pvc(self) -> dict[str, Any] | None:
        return self.kube.get("PersistentVolumeClaim", PVC)

    def pv(self) -> dict[str, Any] | None:
        return self.kube.get("PersistentVolume", PV)

    def served_metrics(self) -> str:
        """What the charm's metrics server on port 9099 would answer. Its last argument is the file."""
        server = next(args for args in reversed(self.processes) if "9099" in args)
        return Path(server[-1]).read_text()


def consumer(app: str = "radarr") -> testing.Relation:
    return testing.Relation("media-storage", remote_app_name=app)


def published(state: testing.State, relation: testing.Relation) -> dict[str, Any] | None:
    data = state.get_relation(relation.id).local_app_data.get("config")
    return json.loads(data) if data else None


@pytest.fixture
def storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Storage]:
    charm = Storage(tmp_path, monkeypatch)
    yield charm
    assert charm.network.unknown == []
