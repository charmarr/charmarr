# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""One Jellyfin charm in a fake cluster.

Only the outside is fake: Jellyfin's API, the Kubernetes API, and the commands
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
from fakes import FakeJellyfin, KubeApi, Network
from ops import testing

from charm import JellyfinCharm

CHARM = Path(__file__).resolve().parents[2]
APP = "jellyfin"
MODEL = "media"
ETC_GROUP = "root:x:0:\n"
ETC_PASSWD = "root:x:0:0:root:/root:/bin/sh\n"


class Jellyfin:
    """The charm, the outside world, and helpers to describe Juju's side."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.folders = {name: tmp_path / name for name in ("config", "etc")}
        for folder in self.folders.values():
            folder.mkdir()
        (self.folders["etc"] / "group").write_text(ETC_GROUP)
        (self.folders["etc"] / "passwd").write_text(ETC_PASSWD)

        self.jellyfin = FakeJellyfin(self.folders["config"])
        self.kube = KubeApi(FakeKube(), APP, MODEL)
        self.network = Network(
            {"localhost:8096": self.jellyfin.handle, "kube.test": self.kube.handle}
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
        shutil.copytree(
            CHARM / "src" / "prometheus_alert_rules", charm / "src" / "prometheus_alert_rules"
        )
        shutil.copytree(CHARM / "src" / "grafana_dashboards", charm / "src" / "grafana_dashboards")
        self.ctx = testing.Context(JellyfinCharm, app_name=APP, charm_root=charm)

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
        jellyfin = testing.Container(
            "jellyfin",
            can_connect=can_connect,
            mounts={
                "config": mount(location="/config", source=self.folders["config"]),
                "etc": mount(location="/etc", source=self.folders["etc"]),
            },
            execs={testing.Exec(["chown"]), testing.Exec(["mkdir"])},
        )
        return {jellyfin}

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
        """Run hooks until the pod is current and the charm has nothing left to write.

        If a hook changed the pod, Kubernetes restarts it. Jellyfin's setup is several steps
        that each need the one before to have settled, which Juju gets from the next hook.
        """
        for _ in range(6):
            before = self.activity()
            state = self.run(self.ctx.on.config_changed(), state)
            if self.kube.pod_is_current():
                if self.activity() == before:
                    return state
            else:
                self.kube.restart_pod()
        raise AssertionError("The charm never settles")

    def hook(self, state: testing.State) -> testing.State:
        """One hook, and the pod restart Kubernetes does after it if the pod changed."""
        state = self.run(self.ctx.on.config_changed(), state)
        if not self.kube.pod_is_current():
            self.kube.restart_pod()
        return state

    def activity(self) -> tuple[int, str]:
        """What a hook changed: writes to Jellyfin and to its config folder."""
        return len(
            self.jellyfin.writes
        ), self.system_xml.read_text() if self.system_xml.exists() else ""

    # --- what the charm left behind

    @property
    def system_xml(self) -> Path:
        return self.folders["config"] / "system.xml"

    def commands(self, container: str) -> list[list[str]]:
        return [list(e.command) for e in self.ctx.exec_history.get(container, [])]

    def served_metrics(self) -> str:
        """What the charm's metrics server on port 9099 would answer. Its last argument is the file."""
        server = next(args for args in reversed(self.processes) if "9099" in args)
        return Path(server[-1]).read_text()


@pytest.fixture
def jelly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Jellyfin]:
    charm = Jellyfin(tmp_path, monkeypatch)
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


def manager(
    kind: str = "radarr",
    name: str | None = None,
    folder: str = "/data/media/movies",
    variant: str = "standard",
) -> testing.Relation:
    name = name or kind
    data = {
        "api_url": f"http://{name}:7878",
        "api_key_secret_id": "secret:1",
        "manager": kind,
        "instance_name": name,
        "quality_profiles": [],
        "root_folders": [folder],
        "variant": variant,
    }
    return testing.Relation(
        "media-manager", remote_app_name=name, remote_app_data={"config": json.dumps(data)}
    )


def published(state: testing.State, relation: testing.Relation) -> dict[str, Any]:
    return json.loads(state.get_relation(relation.id).local_app_data["config"])


def secret_content(state: testing.State, label: str) -> dict[str, str]:
    secret = next(s for s in state.secrets if s.label == label)
    return dict(secret.latest_content or secret.tracked_content)


def api_key(state: testing.State) -> str:
    return secret_content(state, "api-key")["api-key"]
