# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import json
from collections.abc import Iterable, Mapping

from arrna._peers import gather_peers
from arrna._recipe import Recipe
from arrna.contract import (
    Blocked,
    Containers,
    Endpoints,
    Fact,
    Gene,
    Identity,
    Need,
    Peers,
    Report,
    Settings,
)
from arrna.engine import build, run
from arrna.testing._fakes import Fakes

MAX_ROUNDS = 10


class App:
    """One application: a recipe, its fakes and its settings."""

    def __init__(
        self,
        name: str,
        genes: Iterable[Gene],
        *,
        settings: Iterable[Settings] = (),
        containers: Iterable[str] = (),
        leader: bool = True,
        model: str = "test",
    ) -> None:
        self.name = name
        self.recipe: Recipe = build(genes)
        self.fakes = Fakes()
        self.settings: dict[type[Fact], Fact] = {type(s): s for s in settings}
        self.containers = frozenset(containers)
        self.fakes.kube.add_workload(name, *self.containers)
        self.identity = Identity(
            app=name,
            model=model,
            unit=f"{name}/0",
            leader=leader,
            planned_units=1,
            service_host=f"{name}.{model}.svc.cluster.local",
        )

    def base(self, related: Mapping[str, tuple[str, ...]] | None = None) -> dict[type[Fact], Fact]:
        """Return the base facts, without any peers."""
        facts: dict[type[Fact], Fact] = {
            Identity: self.identity,
            Containers: Containers(reachable=self.containers),
            Endpoints: Endpoints(related=related or {}),
        }
        facts.update({kind: kind() for kind in self.recipe.settings if kind not in self.settings})
        facts.update(self.settings)
        for need in self.recipe.needs:
            facts[Peers[need.model]] = gather_peers(need, (), lambda _: None)
        return facts

    def run(
        self, base: Mapping[type[Fact], Fact] | None = None, **options: Iterable[str]
    ) -> Report:
        return run(self.recipe, base or self.base(), self.fakes.ports(), **options)


class World:
    """Runs related apps until none of them changes anything. Does not imitate Juju."""

    def __init__(self, *apps: App) -> None:
        self.apps = {app.name: app for app in apps}
        self._relations: list[tuple[str, str]] = []

    def relate(self, one: str, two: str) -> None:
        """Relate two endpoints, each written as `app:endpoint`."""
        self._relations.append((one, two))

    def unrelate(self, one: str, two: str) -> None:
        self._relations.remove((one, two))

    def settle(self) -> dict[str, Report]:
        for _ in range(MAX_ROUNDS):
            reports = {name: self._run(app) for name, app in self.apps.items()}
            if not any(report.changed for report in reports.values()):
                return reports
        raise AssertionError(f"Still changing after {MAX_ROUNDS} rounds")

    @property
    def writes(self) -> int:
        return sum(app.fakes.writes for app in self.apps.values())

    def _run(self, app: App) -> Report:
        endpoints = {need.endpoint for need in app.recipe.needs}
        related = {endpoint: self._others(app.name, endpoint) for endpoint in endpoints}
        base = app.base({end: tuple(sorted(o)) for end, o in related.items()})
        for need in app.recipe.needs:
            base[Peers[need.model]] = self._peers(need, related[need.endpoint])
        return app.run(base)

    def _others(self, app: str, endpoint: str) -> dict[str, str]:
        """Return the related apps, each with the endpoint on its side."""
        here = f"{app}:{endpoint}"
        pairs = [(a, b) for a, b in self._relations] + [(b, a) for a, b in self._relations]
        return dict(other.split(":", 1) for me, other in pairs if me == here)

    def _peers(self, need: Need, others: Mapping[str, str]) -> Peers | Blocked:
        published: dict[str, str | None] = {}
        secrets: dict[str, Mapping[str, str]] = {}
        for name, endpoint in others.items():
            fakes = self.apps[name].fakes
            data = fakes.relations.published.get(endpoint)
            if data is None:
                published[name] = None
                continue
            # A secret ID is only unique within one app here, so add the app's name.
            data = dict(data)
            for field in need.secrets:
                label = str(data.get(field) or "").removeprefix("secret:")
                if (endpoint, label) in fakes.relations.shared:
                    data[field] = f"{name}/{label}"
                    secrets[data[field]] = fakes.secrets.stored[label]
            published[name] = json.dumps(data)
        return gather_peers(need, published.items(), secrets.get)
