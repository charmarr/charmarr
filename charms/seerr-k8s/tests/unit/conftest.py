# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""One Seerr charm in a fake cluster.

Only the outside is fake: Seerr's API, the Kubernetes API, and the commands the charm runs in
its container. Tests assert what the charm leaves behind.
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
import ops
import pytest
from arrna.juju import charm_class
from arrna.testing import FakeKube
from fakes import FakeSeerr, KubeApi, Network
from genes import arr_app
from ops import testing

from charm import ACTIONS, RECIPE

CHARM = Path(__file__).resolve().parents[2]
APP = "seerr"
MODEL = "media"


def runs_as(uid: int, gid: int) -> type:
    """The charm, running Seerr as this user instead of 1000.

    Pebble reports the real owner of the test's folders, and chown is faked, so /app/config
    looks like the app's own only if the app's user is whoever runs the tests.
    """
    fixed = arr_app.run_as(uid=uid, gid=gid)
    genes = tuple(fixed if gene.name == fixed.name else gene for gene in RECIPE)
    base = charm_class(genes, actions=ACTIONS)
    # Defined in charm.py, as far as the test framework looks for charmcraft.yaml.
    return type("SeerrCharm", (base,), {"__module__": "charm"})


class Seerr:
    """The charm, the outside world, and helpers to describe Juju's side."""

    def __init__(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, uid: int | None = None
    ) -> None:
        self.config = tmp_path / "config"
        self.config.mkdir()
        self.seerr = FakeSeerr(self.config)
        self.kube = KubeApi(FakeKube(), APP, MODEL)
        self.network = Network(
            {"localhost:5055": self.seerr.handle, "kube.test": self.kube.handle}
        )
        monkeypatch.setattr(
            httpx.HTTPTransport, "handle_request", lambda _, request: self.network.handle(request)
        )
        # Retries back off with real sleeps.
        monkeypatch.setattr(time, "sleep", lambda _: None)
        self._kube_config(tmp_path, monkeypatch)
        self.processes = self._record_processes(monkeypatch)
        self._launch: tuple[Any, ...] = ()
        # Kept between hooks, like the charm's folder on a real unit.
        charm = tmp_path / "charm"
        charm.mkdir()
        shutil.copy(CHARM / "charmcraft.yaml", charm)
        uid = os.getuid() if uid is None else uid
        self.ctx = testing.Context(runs_as(uid, uid), app_name=APP, charm_root=charm)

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
        seerr = testing.Container(
            "seerr",
            can_connect=can_connect,
            mounts={"config": testing.Mount(location="/app/config", source=self.config)},
            execs={testing.Exec([c]) for c in ("chown", "mkdir", "mv", "sh", "tar", "rm")},
        )
        return {seerr}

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
        state = self.ctx.run(event, state)
        self._follow(state)
        return state

    def _follow(self, state: testing.State) -> None:
        """Start Seerr when the pod's service runs, and again when its definition changed."""
        container = state.get_container("seerr")
        service = container.plan.services.get("seerr")
        status = container.service_statuses.get("seerr")
        if service is None or status != ops.pebble.ServiceStatus.ACTIVE:
            return
        launch = (service.command, tuple(sorted(service.environment.items())))
        if launch != self._launch:
            self._launch = launch
            self.seerr.start()

    def reconcile(self, state: testing.State) -> testing.State:
        """Run hooks until the pod is current and the charm has nothing left to write.

        Seerr starts between two hooks and writes its key, which Juju gets to know only from
        the next hook.
        """
        for _ in range(8):
            before = self.activity(state)
            state = self.hook(state)
            if self.activity(state) == before:
                return state
        raise AssertionError("The charm never settles")

    def hook(self, state: testing.State) -> testing.State:
        """One hook, and the pod restart Kubernetes does after it if the pod changed."""
        state = self.run(self.ctx.on.config_changed(), state)
        if not self.kube.pod_is_current():
            self.kube.restart_pod()
        return state

    def activity(self, state: testing.State) -> tuple[Any, ...]:
        """What a hook changed: writes to Seerr, its settings, the secrets and the launch."""
        secrets = sorted(
            (s.label or "", json.dumps(s.latest_content or s.tracked_content, sort_keys=True))
            for s in state.secrets
            if s.owner
        )
        settings = (self.config / "settings.json").read_text() if self._settings.exists() else ""
        return len(self.seerr.writes), settings, secrets, self._launch

    # --- what the charm left behind

    @property
    def _settings(self) -> Path:
        return self.config / "settings.json"

    def commands(self, container: str) -> list[list[str]]:
        return [list(e.command) for e in self.ctx.exec_history.get(container, [])]

    def served_metrics(self) -> str:
        """What the charm's metrics server on port 9099 would answer. Its last argument is the file."""
        server = next(args for args in reversed(self.processes) if "9099" in args)
        return Path(server[-1]).read_text()


@pytest.fixture
def seerr_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Seerr]:
    charm = Seerr(tmp_path, monkeypatch)
    yield charm
    assert charm.network.unknown == []


# --- relations


def secret(content: dict[str, str], name: str) -> testing.Secret:
    """A secret another app shared with Seerr."""
    return testing.Secret(tracked_content=content, id=f"secret:{name}", owner=None)


def manager(
    kind: str = "radarr",
    name: str | None = None,
    folder: str = "/data/media/movies",
    variant: str = "standard",
    key: str | None = None,
    profiles: tuple[tuple[int, str], ...] = ((1, "Any"), (2, "HD-1080p")),
    base_path: str | None = None,
) -> tuple[testing.Relation, testing.Secret]:
    name = name or kind
    shared = secret({"api-key": key or f"{name}-key"}, f"{name}-api-key")
    data = {
        "api_url": f"http://{name}.{MODEL}.svc.cluster.local:{7878 if kind == 'radarr' else 8989}",
        "api_key_secret_id": shared.id,
        "manager": kind,
        "instance_name": name,
        "base_path": base_path,
        "quality_profiles": [{"id": i, "name": n} for i, n in profiles],
        "root_folders": [folder],
        "variant": variant,
    }
    relation = testing.Relation(
        "media-manager", remote_app_name=name, remote_app_data={"config": json.dumps(data)}
    )
    return relation, shared


def media_server(
    kind: str = "jellyfin", login: tuple[str, str] | None = ("charmarr", "pw")
) -> tuple[testing.Relation, testing.Secret | None]:
    shared = secret({"username": login[0], "password": login[1]}, kind) if login else None
    data = {
        "name": kind,
        "api_url": f"http://{kind}.{MODEL}.svc.cluster.local:8096",
        "web_url": None,
        "server": kind,
        "credentials_secret_id": shared.id if shared else None,
    }
    relation = testing.Relation(
        "media-server", remote_app_name=kind, remote_app_data={"config": json.dumps(data)}
    )
    return relation, shared


def with_(
    state: testing.State, *items: tuple[testing.Relation, testing.Secret | None] | testing.Relation
) -> testing.State:
    """The state, with relations and the secrets that came with them."""
    from dataclasses import replace

    relations, secrets = set(state.relations), set(state.secrets)
    for item in items:
        if isinstance(item, tuple):
            relations.add(item[0])
            if item[1] is not None:
                secrets.add(item[1])
        else:
            relations.add(item)
    return replace(state, relations=relations, secrets=secrets)


def published(state: testing.State, relation: testing.Relation) -> dict[str, Any]:
    return json.loads(state.get_relation(relation.id).local_app_data["config"])


def secret_content(state: testing.State, label: str) -> dict[str, str]:
    owned = next(s for s in state.secrets if s.label == label)
    return dict(owned.latest_content or owned.tracked_content)


def api_key(state: testing.State) -> str:
    return secret_content(state, "api-key")["api-key"]
