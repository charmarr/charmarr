# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""One gluetun charm in a fake cluster.

Only the outside is fake: the Kubernetes API, gluetun's control API, the
internet behind the tunnel, and the clock. Tests assert what the charm leaves
behind: objects in Kubernetes, Pebble plans and files, relation data, status.
"""

import json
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
from fakes import Clock, Gluetun, KubeApi, Network
from ops import testing

from charm import GluetunCharm

CHARM = Path(__file__).resolve().parents[2]
APP = "gluetun"
MODEL = "media"
CLUSTER_DNS = "10.152.183.10"
API_SERVER = "192.168.0.132"
KEY = "wg-private-key"

NORDVPN = {"cluster-cidrs": "10.1.0.0/16,10.152.183.0/24", "vpn-provider": "nordvpn"}
CUSTOM = {
    "cluster-cidrs": "10.1.0.0/16",
    "vpn-provider": "custom",
    "wireguard-addresses": "10.64.0.2/32",
    "vpn-endpoint-ip": "192.0.2.1",
    "wireguard-public-key": "server-public-key",
}


class Charm:
    """The charm, the outside world, and helpers to describe Juju's side."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.clock = Clock()
        monkeypatch.setattr(time, "sleep", self.clock.sleep)
        self.kube = KubeApi(FakeKube())
        self._workload()
        self.gluetun = Gluetun()
        network = Network(self.kube, self.gluetun)
        monkeypatch.setattr(
            httpx.HTTPTransport, "handle_request", lambda _, request: network.handle(request)
        )
        self._kube_config(tmp_path, monkeypatch)
        self.processes = self._record_processes(monkeypatch)
        # Kept between hooks, like the charm's folder on a real unit.
        charm = tmp_path / "charm"
        charm.mkdir()
        shutil.copy(CHARM / "charmcraft.yaml", charm)
        shutil.copytree(CHARM / "src", charm / "src")
        self.ctx = testing.Context(GluetunCharm, app_name=APP, charm_root=charm)
        self.secret = testing.Secret({"private-key": KEY})

    def _workload(self) -> None:
        """What is there before the charm runs: its StatefulSet and pod, the API server, cluster DNS."""
        self.kube.cluster.add_workload(APP, "charm", "gluetun", "gluetun-exporter")
        sts = self.kube.cluster.objects["StatefulSet", APP]
        sts["spec"] |= {"selector": {"matchLabels": {"app": APP}}, "serviceName": APP}
        self.kube.restart_pod(APP)
        self.kube.cluster.objects["EndpointSlice", "kubernetes"] = {
            "metadata": {
                "name": "kubernetes",
                "namespace": "default",
                "labels": {"kubernetes.io/service-name": "kubernetes"},
            },
            "endpoints": [{"addresses": [API_SERVER]}],
            "ports": [{"name": "https", "port": 6443}],
        }
        self.kube.cluster.objects["Service", "coredns"] = {
            "metadata": {"name": "coredns", "namespace": "kube-system"},
            "spec": {"clusterIP": CLUSTER_DNS},
        }

    def _kube_config(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Credentials for https://kube.test: a kubeconfig, and the pod's service account."""
        config = {
            "apiVersion": "v1",
            "kind": "Config",
            "clusters": [{"name": "c", "cluster": {"server": "https://kube.test"}}],
            "users": [{"name": "u", "user": {"token": "token"}}],
            "contexts": [
                {"name": "x", "context": {"cluster": "c", "user": "u", "namespace": MODEL}}
            ],
            "current-context": "x",
        }
        kubeconfig = tmp_path / "kubeconfig"
        kubeconfig.write_text(json.dumps(config))
        monkeypatch.setenv("KUBECONFIG", str(kubeconfig))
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

    def state(
        self, config: dict[str, Any], *relations: testing.RelationBase, **changes: Any
    ) -> testing.State:
        """A unit with the WireGuard key secret, which `config` uses unless it says otherwise.

        A None in `config` leaves that option unset.
        """
        config = {"wireguard-private-key-secret": self.secret.id, **config}
        defaults: dict[str, Any] = {
            "leader": True,
            "config": {key: value for key, value in config.items() if value is not None},
            "relations": set(relations),
            "secrets": {self.secret},
            "containers": {
                testing.Container("gluetun", can_connect=True),
                testing.Container("gluetun-exporter", can_connect=True),
            },
            "model": testing.Model(name=MODEL),
        }
        return testing.State(**{**defaults, **changes})

    def run(self, event: Any, state: testing.State) -> testing.State:
        return self.ctx.run(event, state)

    def hook(self, state: testing.State) -> testing.State:
        return self.run(self.ctx.on.update_status(), state)

    def deploy(self, state: testing.State) -> testing.State:
        """Run hooks, restarting the pod when the charm changes it, until it settles."""
        for _ in range(4):
            generation = self.statefulset()["metadata"]["generation"]
            state = self.hook(state)
            if self.statefulset()["metadata"]["generation"] == generation:
                return state
            self.kube.restart_pod(APP)
        raise AssertionError("The charm changes the pod on every hook")

    # --- what the charm left behind

    def statefulset(self) -> dict[str, Any]:
        sts = self.kube.get("StatefulSet", APP)
        assert sts is not None
        return sts

    def container(self, name: str) -> dict[str, Any] | None:
        template = self.statefulset()["spec"]["template"]["spec"]
        every = template["containers"] + template.get("initContainers", [])
        return next((c for c in every if c["name"] == name), None)

    def file(self, state: testing.State, container: str, path: str) -> str | None:
        root = state.get_container(container).get_filesystem(self.ctx)
        found = root / path.lstrip("/")
        return found.read_text() if found.exists() else None


def environment(state: testing.State) -> dict[str, str]:
    """Gluetun's environment, without what ArrNA adds for itself."""
    plan = state.get_container("gluetun").plan
    found = plan.services["gluetun"].environment if "gluetun" in plan.services else {}
    return {key: value for key, value in found.items() if not key.startswith("__ARRNA")}


def gateway(app: str = "qbittorrent") -> testing.Relation:
    return testing.Relation("vpn-gateway", remote_app_name=app)


def published(state: testing.State, relation: testing.Relation) -> dict[str, Any] | None:
    data = state.get_relation(relation.id).local_app_data.get("config")
    return json.loads(data) if data else None


@pytest.fixture
def charm(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Charm]:
    yield Charm(tmp_path, monkeypatch)
