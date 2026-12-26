# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Runs the toy charm in ops.testing. Only HTTP, Kubernetes and processes are fakes."""

import json
import time
from pathlib import Path
from typing import Any

import pytest
import yaml
from ops import testing

import arrna.juju._charm as adapter
import arrna.juju.ports as real
from _toy import RECIPE
from arrna.juju import charm_class
from arrna.ports import HttpResponse, PortError
from arrna.testing import FakeHttp, FakeKube, FakeProcess
from charm import ping

TOY = Path(__file__).parents[2] / "charms" / "toy"
MANIFEST = yaml.safe_load((TOY / "charmcraft.yaml").read_text())


class Toy:
    """One toy charm. The pod is replaced as soon as the charm asks for it."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.http = FakeHttp()
        self.http.answer = lambda method, url, body: HttpResponse(status=200, body="hello")
        self.kube = FakeKube()
        self.kube.add_workload("toy", "web")
        self.process = FakeProcess()
        self.slept: list[float] = []
        monkeypatch.setattr(time, "sleep", self.slept.append)
        monkeypatch.setattr(adapter, "STOP_MARKERS", tmp_path)
        monkeypatch.setattr(real, "RealHttp", lambda: self.http)
        monkeypatch.setattr(real, "RealKube", lambda: self.kube)
        monkeypatch.setattr(real, "LocalProcess", lambda folder, unit: self.process)
        monkeypatch.setattr(real.PebbleFiles, "owner", lambda *_: (1234, 1234))
        monkeypatch.setattr(real.PebbleFiles, "make_dir", lambda *_, **__: None)
        self.context = testing.Context(
            charm_class(RECIPE, actions={"ping": ping}),
            meta={k: v for k, v in MANIFEST.items() if k not in ("config", "actions")},
            config=MANIFEST["config"],
            actions=MANIFEST["actions"],
            app_name="toy",
        )
        self.storage = testing.Storage("config")
        self.config = tmp_path / "config"
        self.config.mkdir()

    def app_is_down(self) -> None:
        def refuse(method: str, url: str, body: Any) -> HttpResponse:
            raise PortError("Connection refused")

        self.http.answer = refuse

    def state(self, **changes: Any) -> testing.State:
        defaults: dict[str, Any] = {
            "leader": True,
            "containers": {self.container()},
            "storages": {self.storage},
        }
        return testing.State(**{**defaults, **changes})

    def container(self) -> testing.Container:
        mount = testing.Mount(location="/config", source=self.config)
        return testing.Container("web", can_connect=True, mounts={"config": mount})

    def run(self, event: Any, state: testing.State) -> testing.State:
        return self.context.run(event, state)

    def settle(self, state: testing.State) -> testing.State:
        """Deploy: the first hook patches the pod, the next one runs in the new pod."""
        state = self.run(self.context.on.config_changed(), state)
        self.kube.restart_pod("toy")
        return self.run(self.context.on.update_status(), state)


def published(state: testing.State, relation: testing.Relation) -> dict[str, Any]:
    return json.loads(state.get_relation(relation.id).local_app_data["config"])
