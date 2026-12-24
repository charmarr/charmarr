# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""One FlareSolverr charm in a fake cluster.

Only the outside is fake: FlareSolverr's API and the commands the charm runs in its
containers. Tests assert what the charm leaves behind.
"""

import json
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fakes import FakeFlareSolverr, Network
from ops import testing

from charm import FlareSolverrCharm

CHARM = Path(__file__).resolve().parents[2]
APP = "flaresolverr"
MODEL = "media"


class FlareSolverr:
    """The charm, the outside world, and helpers to describe Juju's side."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.api = FakeFlareSolverr()
        self.network = Network({"localhost:8191": self.api.handle})
        monkeypatch.setattr(
            httpx.HTTPTransport, "handle_request", lambda _, request: self.network.handle(request)
        )
        self.processes = self._record_processes(monkeypatch)
        # Kept between hooks, like the charm's folder on a real unit.
        charm = tmp_path / "charm"
        charm.mkdir()
        shutil.copy(CHARM / "charmcraft.yaml", charm)
        for folder in ("prometheus_alert_rules", "prometheus_alert_rules_extended"):
            shutil.copytree(CHARM / "src" / folder, charm / "src" / folder)
        shutil.copytree(CHARM / "src" / "grafana_dashboards", charm / "src" / "grafana_dashboards")
        self.ctx = testing.Context(FlareSolverrCharm, app_name=APP, charm_root=charm)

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

    def state(self, *relations: testing.RelationBase, **changes: Any) -> testing.State:
        defaults: dict[str, Any] = {
            "leader": True,
            "containers": {testing.Container("flaresolverr", can_connect=True)},
            "relations": set(relations),
            "model": testing.Model(name=MODEL),
        }
        return testing.State(**{**defaults, **changes})

    def run(self, state: testing.State) -> testing.State:
        return self.ctx.run(self.ctx.on.config_changed(), state)

    def join(self, relation: testing.Relation, state: testing.State) -> testing.State:
        return self.ctx.run(self.ctx.on.relation_joined(relation), state)

    def served_metrics(self) -> str:
        """What the charm's metrics server on port 9099 would answer. Its last argument is the file."""
        server = next(args for args in reversed(self.processes) if "9099" in args)
        return Path(server[-1]).read_text()


@pytest.fixture
def flare(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FlareSolverr]:
    charm = FlareSolverr(tmp_path, monkeypatch)
    yield charm
    assert charm.network.unknown == []


def published(state: testing.State, relation: testing.Relation) -> dict[str, Any]:
    return json.loads(state.get_relation(relation.id).local_app_data["config"])
