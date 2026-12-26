# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Related fake apps, each answering with what the others published."""

import json
from typing import Any, Protocol

from arrna import Fact, Peers, Report
from arrna._peers import gather_peers
from arrna.testing import App, World

STORAGE = "media-storage"
SHARED = json.dumps({"pvc_name": "shared", "puid": 1001, "pgid": 1002})


class Wrapped(Protocol):
    app: App


class Stack(World):
    """Like `World`, run the way Juju runs them: a patched pod restarts before the next run.

    Every app finds the same shared storage, and keeps the facts its wrapper gives it.
    """

    def __init__(self, *apps: Wrapped) -> None:
        super().__init__(*(a.app for a in apps))
        self._facts = {a.app.name: _facts(a) for a in apps}

    def _run(self, app: App) -> Report:
        endpoints = {need.endpoint for need in app.recipe.needs}
        related = {endpoint: self._others(app.name, endpoint) for endpoint in endpoints}
        names = {endpoint: tuple(sorted(others)) for endpoint, others in related.items()}
        if STORAGE in endpoints:
            names[STORAGE] = ("storage",)
        base = app.base(names)
        for need in app.recipe.needs:
            if need.endpoint == STORAGE:
                base[Peers[need.model]] = gather_peers(need, [("storage", SHARED)], lambda _: None)
            else:
                base[Peers[need.model]] = self._peers(need, related[need.endpoint])
        base.update(self._facts[app.name])
        report = app.run(base)
        if report.pod_outdated:
            app.fakes.kube.restart_pod(app.name)
            return report.model_copy(update={"changed": True})
        return report


def _facts(wrapped: Any) -> dict[type[Fact], Fact]:
    facts: dict[type[Fact], Fact] = dict(getattr(wrapped, "facts", {}))
    if ingress := getattr(wrapped, "ingress", None):
        facts[type(ingress)] = ingress
    return facts
