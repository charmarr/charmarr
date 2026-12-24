# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""One Crowsnest charm among a fake fleet.

Only the outside is fake: the topology endpoint of each charm, which is answered over HTTP, and
the background process that serves the graph, which is recorded instead of started. Tests assert
what the charm leaves behind.
"""

import json
import shutil
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest
import yaml
from ops import testing

from charm import CharmarrCrowsnestCharm

CHARM = Path(__file__).resolve().parents[2]
APP = "crowsnest"
MODEL = "charmarr"
GRAPH_PORT = 9098

type Route = Callable[[httpx.Request], httpx.Response]


def bound(relation: str, *, bound: bool, required: bool = False) -> str:
    return (
        f'charmarr_relation_bound{{relation="{relation}",role="requires",'
        f'required="{str(required).lower()}"}} {int(bound)}'
    )


def edge(relation: str, from_app: str, to_app: str) -> str:
    return (
        f'charmarr_relation_edge{{relation="{relation}",from_app="{from_app}",'
        f'to_app="{to_app}"}} 1'
    )


def metrics(*lines: str) -> str:
    return "\n".join(lines) + "\n"


class Member:
    """A Charmarr charm that is related to Crowsnest, with its topology endpoint."""

    def __init__(self, app: str, model: str = MODEL, text: str | None = "") -> None:
        self.app = app
        self.model = model
        self.text = text
        self.status = 200
        self.polled = 0

    @property
    def host(self) -> str:
        return f"{self.app}.{self.model}.svc.cluster.local:9099"

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.polled += 1
        if self.text is None:
            raise httpx.ConnectError("The pod is gone", request=request)
        return httpx.Response(self.status, text=self.text)

    def relation(self, **data: Any) -> testing.Relation:
        published = {
            "topology_url": f"http://{self.host}/metrics",
            "app_name": self.app,
            "model_name": self.model,
            **data,
        }
        return testing.Relation(
            "crowsnest",
            remote_app_name=self.app,
            remote_app_data={"config": json.dumps(published)},
        )


class Crowsnest:
    """The charm, the fleet around it, and helpers to describe Juju's side."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.members: dict[str, Member] = {}
        monkeypatch.setattr(
            httpx.HTTPTransport, "handle_request", lambda _, request: self._route(request)
        )
        self.processes = self._record_processes(monkeypatch)
        # Kept between hooks, like the charm's folder on a real unit.
        self.root = tmp_path / "charm"
        self.root.mkdir()
        shutil.copy(CHARM / "charmcraft.yaml", self.root)
        shutil.copytree(CHARM / "src", self.root / "src")
        self.ctx = testing.Context(CharmarrCrowsnestCharm, app_name=APP, charm_root=self.root)

    def _route(self, request: httpx.Request) -> httpx.Response:
        host = urlsplit(str(request.url)).netloc
        member = next((m for m in self.members.values() if m.host == host), None)
        if member is None:
            raise httpx.ConnectError(f"No route to {host}", request=request)
        return member.answer(request)

    def _record_processes(self, monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
        started: list[list[str]] = []

        class Recorded:
            # Above Linux's pid_max, so it is never alive.
            pid = 2**22 + 1

            def __init__(self, args: list[str], **_: Any) -> None:
                started.append([str(arg) for arg in args])

        monkeypatch.setattr(subprocess, "Popen", Recorded)
        return started

    # --- the fleet

    def join(self, app: str, *lines: str, model: str = MODEL, **data: Any) -> testing.Relation:
        member = Member(app, model, metrics(*lines))
        self.members[f"{model}/{app}"] = member
        return member.relation(**data)

    def lose(self, app: str, model: str = MODEL) -> None:
        self.members[f"{model}/{app}"].text = None

    # --- Juju's side

    def state(self, *relations: testing.RelationBase, **changes: Any) -> testing.State:
        defaults: dict[str, Any] = {
            "leader": True,
            "relations": set(relations),
            "model": testing.Model(name=MODEL),
        }
        return testing.State(**{**defaults, **changes})

    def run(self, event: Any, state: testing.State) -> testing.State:
        return self.ctx.run(event, state)

    def reconcile(self, state: testing.State) -> testing.State:
        return self.run(self.ctx.on.update_status(), state)

    # --- what the charm left behind

    def served(self) -> dict[str, Any]:
        """What the graph server on its port would answer. Its last argument is the file."""
        server = next(args for args in reversed(self.processes) if str(GRAPH_PORT) in args)
        return json.loads(Path(server[-1]).read_text())

    def served_metrics(self) -> dict[str, float]:
        server = next(args for args in reversed(self.processes) if "9099" in args)
        lines = (line.rsplit(" ", 1) for line in Path(server[-1]).read_text().splitlines())
        return {name: float(value) for name, value in lines if not name.startswith("#")}

    def nodes(self) -> dict[str, dict[str, Any]]:
        return {node["id"]: node for node in self.served()["nodes"]}

    def edges(self) -> set[tuple[str, str, str]]:
        return {(e["source"], e["mainstat"], e["target"]) for e in self.served()["edges"]}


def slos_of(state: testing.State, relation: testing.Relation) -> list[dict[str, Any]]:
    published = state.get_relation(relation.id).local_app_data.get("slos")
    return yaml.safe_load(published) if published else []


@pytest.fixture
def crowsnest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Crowsnest]:
    yield Crowsnest(tmp_path, monkeypatch)
