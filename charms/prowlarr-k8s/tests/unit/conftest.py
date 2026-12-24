# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""One Prowlarr charm in a fake cluster.

Only the outside is fake: Prowlarr's API, the Kubernetes API, and the commands
the charm runs in its containers. Tests assert what the charm leaves behind.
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
from arrna.juju.ports import PebbleFiles
from arrna.testing import FakeKube
from fakes import FakeProwlarr, KubeApi, Network
from ops import testing

from charm import ProwlarrCharm

CHARM = Path(__file__).resolve().parents[2]
APP = "prowlarr"
MODEL = "media"
ETC_GROUP = "root:x:0:\n"
ETC_PASSWD = "root:x:0:0:root:/root:/bin/sh\n"


class Prowlarr:
    """The charm, the outside world, and helpers to describe Juju's side."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.folders = {name: tmp_path / name for name in ("config", "etc")}
        for folder in self.folders.values():
            folder.mkdir()
        (self.folders["etc"] / "group").write_text(ETC_GROUP)
        (self.folders["etc"] / "passwd").write_text(ETC_PASSWD)

        self.prowlarr = FakeProwlarr(self.folders["config"])
        self.kube = KubeApi(FakeKube(), APP, MODEL)
        self.network = Network(
            {"localhost:9696": self.prowlarr.handle, "kube.test": self.kube.handle}
        )
        monkeypatch.setattr(
            httpx.HTTPTransport, "handle_request", lambda _, request: self.network.handle(request)
        )
        # Retries back off with real sleeps.
        monkeypatch.setattr(time, "sleep", lambda _: None)
        self._kube_config(tmp_path, monkeypatch)
        self.processes = self._record_processes(monkeypatch)
        self._fake_chown(monkeypatch)
        # Kept between hooks, like the charm's folder on a real unit.
        charm = tmp_path / "charm"
        charm.mkdir()
        shutil.copy(CHARM / "charmcraft.yaml", charm)
        self.ctx = testing.Context(ProwlarrCharm, app_name=APP, charm_root=charm)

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

    @staticmethod
    def _fake_chown(monkeypatch: pytest.MonkeyPatch) -> None:
        """Make chown work in tests by tracking ownership in memory.

        The ops testing framework reads real file ownership via stat(), but the
        faked chown exec does not change the filesystem.  This causes EnsureOwner
        to fire on every pass, blocking the API phase.  Tracking ownership here
        lets the engine settle.
        """
        owners: dict[tuple[str, str], tuple[int, int]] = {}
        real_owner = PebbleFiles.owner
        real_set_owner = PebbleFiles.set_owner

        def fake_owner(self: PebbleFiles, container: str, path: str) -> tuple[int, int] | None:
            recorded = owners.get((container, path))
            if recorded is not None:
                return recorded
            return real_owner(self, container, path)

        def fake_set_owner(
            self: PebbleFiles, container: str, path: str, *, uid: int, gid: int
        ) -> None:
            owners[(container, path)] = (uid, gid)
            real_set_owner(self, container, path, uid=uid, gid=gid)

        monkeypatch.setattr(PebbleFiles, "owner", fake_owner)
        monkeypatch.setattr(PebbleFiles, "set_owner", fake_set_owner)

    # --- Juju's side

    def containers(self, *, can_connect: bool = True) -> set[testing.Container]:
        mount = testing.Mount
        prowlarr = testing.Container(
            "prowlarr",
            can_connect=can_connect,
            mounts={
                "config": mount(location="/config", source=self.folders["config"]),
                "etc": mount(location="/etc", source=self.folders["etc"]),
            },
            execs={testing.Exec(["chown"]), testing.Exec(["mkdir"])},
        )
        scraparr = testing.Container("scraparr", can_connect=can_connect)
        return {prowlarr, scraparr}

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
        return self.prowlarr._setting(name)

    def commands(self, container: str) -> list[list[str]]:
        return [list(e.command) for e in self.ctx.exec_history.get(container, [])]

    def served_metrics(self) -> str:
        """What the charm's metrics server on port 9099 would answer. Its last argument is the file."""
        server = next(args for args in reversed(self.processes) if "9099" in args)
        return Path(server[-1]).read_text()


@pytest.fixture
def prowlarr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Prowlarr]:
    charm = Prowlarr(tmp_path, monkeypatch)
    yield charm
    assert charm.network.unknown == []


# --- relations


def radarr(
    name: str = "radarr", key: str = "radarrkey", base_path: str | None = "/radarr"
) -> tuple[testing.Relation, testing.Secret]:
    return manager("radarr", name, key, base_path)


def sonarr(
    name: str = "sonarr", key: str = "sonarrkey"
) -> tuple[testing.Relation, testing.Secret]:
    return manager("sonarr", name, key, None)


def manager(
    kind: str, name: str, key: str, base_path: str | None
) -> tuple[testing.Relation, testing.Secret]:
    secret = testing.Secret({"api-key": key})
    data = {
        "api_url": f"http://{name}.{MODEL}.svc.cluster.local:7878",
        "api_key_secret_id": secret.id,
        "manager": kind,
        "instance_name": name,
        "base_path": base_path,
    }
    relation = testing.Relation(
        "media-indexer", remote_app_name=name, remote_app_data={"config": json.dumps(data)}
    )
    return relation, secret


def flaresolverr(
    url: str = f"http://flaresolverr.{MODEL}.svc.cluster.local:8191",
) -> testing.Relation:
    return testing.Relation(
        "flaresolverr",
        remote_app_name="flaresolverr",
        remote_app_data={"config": json.dumps({"url": url})},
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


def ingress(url: str = "http://10.0.0.1/media-prowlarr") -> testing.Relation:
    return testing.Relation(
        "ingress", remote_app_name="traefik", remote_app_data={"ingress": json.dumps({"url": url})}
    )


def published(state: testing.State, relation: testing.Relation) -> dict[str, Any]:
    return json.loads(state.get_relation(relation.id).local_app_data["config"])


def api_key(state: testing.State) -> str:
    secret = next(s for s in state.secrets if s.label == "api-key")
    return (secret.latest_content or secret.tracked_content)["api-key"]
