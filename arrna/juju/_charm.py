# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Builds the charm class. Every Juju event runs the same loop, once per hook."""

import logging
import os
import time
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any, ClassVar

import ops

from arrna._recipe import Recipe
from arrna.contract import Action, Gene, Identity, Report
from arrna.engine import build, evaluate, run, teardown
from arrna.juju.facts import JujuFacts
from arrna.juju.ports import preload, real_ports
from arrna.juju.runtime.warm import ADDRESS, serve
from arrna.juju.secrets import JujuSecrets
from arrna.juju.status import statuses
from arrna.ports import Kube, Memory, PortError

logger = logging.getLogger(__name__)

# Seconds a hook waits for the restart to cancel it. Kubernetes may take a while to get to
# the pod when many apps change at once; a hook that gives up first leaves the next one to fail.
RESTART_WAIT = 60
# The pod's own /tmp: a replacement pod starts without the marker.
STOP_MARKERS = Path("/tmp")

type PlainAction = Callable[[ops.CharmBase, ops.ActionEvent], None]

_NOT_FOR_THE_LOOP = (
    ops.ActionEvent,
    ops.CollectStatusEvent,
    ops.CollectMetricsEvent,
    # The pod is on its way out. Its replacement runs the loop again.
    ops.StopEvent,
    ops.RemoveEvent,
)


def express(
    genes: Iterable[Gene] | type[ops.CharmBase],
    *,
    actions: Mapping[str, PlainAction] | None = None,
    memory: str = "config",
) -> None:
    """Run a recipe as a charm. This is all a `charm.py` needs to call.

    `genes` may also be a class from `charm_class`, with the other arguments given there.
    `actions` holds handlers for actions no gene covers.
    `memory` names the storage where `Once` remembers what it did.
    """
    charm = (
        genes if isinstance(genes, type) else charm_class(genes, actions=actions, memory=memory)
    )
    if address := os.environ.get(ADDRESS):
        preload()
        serve(lambda: ops.main(charm), address)
    ops.main(charm)


def charm_class(
    genes: Iterable[Gene],
    *,
    actions: Mapping[str, PlainAction] | None = None,
    memory: str = "config",
) -> type[ops.CharmBase]:
    class Charm(_ArrnaCharm):
        recipe = build(genes)
        plain_actions: ClassVar = dict(actions or {})
        memory_storage = memory

    return Charm


class _ArrnaCharm(ops.CharmBase):
    recipe: ClassVar[Recipe]
    plain_actions: ClassVar[dict[str, PlainAction]]
    memory_storage: ClassVar[str]

    def __init__(self, framework: ops.Framework) -> None:
        super().__init__(framework)
        self._report: Report | None = None
        self._leaving = False
        self._all_ports: dict[type, Any] | None = None
        # Ops only holds weak references, so without this the libraries would vanish.
        self._libraries: dict[str, ops.Object] = {
            offer.endpoint: offer.create(self)
            for gene in self.recipe.source
            for offer in gene.offers
        }
        self._facts = JujuFacts(self, self.recipe, self._libraries)
        self._secrets = JujuSecrets(self, self.recipe.credentials)
        self._actions = {a.name: a for gene in self.recipe.source for a in gene.actions}

        # Observers run in this order. Coming last, the loop sees what the libraries did,
        # and needs none of their own events, because those fire inside Juju's event.
        for event in self.on.events().values():
            if not issubclass(event.event_type, _NOT_FOR_THE_LOOP):
                framework.observe(event, self._on_event)
        framework.observe(self.on.stop, self._on_stop)
        framework.observe(self.on.remove, self._on_remove)
        framework.observe(self.on.collect_unit_status, self._on_collect_status)
        for name in self._actions:
            framework.observe(self.on[name].action, self._on_action)
        for name in self.plain_actions:
            framework.observe(self.on[name].action, self._on_plain_action)

    @property
    def _me(self) -> Identity:
        me = self._facts[Identity]
        assert isinstance(me, Identity)
        return me

    def _on_event(self, event: ops.EventBase) -> None:
        if self._me.planned_units == 0:
            logger.info("The application is being removed, leaving everything as it is")
            self._leaving = True
            return
        # Asked first: once this hook changes the pod, Kubernetes marks it for deletion at once.
        terminating = self._terminating()
        report = self._run(rotate=self._due_for_rotation(event))
        if report.pod_outdated and not terminating:
            self._wait_for_restart()

    def _wait_for_restart(self) -> None:
        """Juju reruns a hook only if it is still running when the agent is told to stop. A
        hook that ends first lets Juju start the next one, which then counts as failed.

        A hook that starts after `stop`, or in a pod already being deleted, must not wait: it
        would outlast the grace period and be killed, which counts as failed too.
        """
        if self._leaving or self._stopped():
            return
        logger.info("Waiting for Kubernetes to replace this pod")
        time.sleep(RESTART_WAIT)

    def _stop_marker(self) -> Path:
        return STOP_MARKERS / f"arrna-stopped-{self.unit.name.replace('/', '-')}"

    def _stopped(self) -> bool:
        return self._stop_marker().exists()

    def _terminating(self) -> bool:
        try:
            pod = self._ports()[Kube].get(
                "v1", "Pod", self._me.unit.replace("/", "-"), self._me.model
            )
        except PortError:
            return False
        return not pod or bool(pod.get("metadata", {}).get("deletionTimestamp"))

    def _on_stop(self, _: ops.StopEvent) -> None:
        self._leaving = True
        # Hooks run in separate processes, so later ones learn of the stop from this file.
        self._stop_marker().touch()

    def _on_remove(self, _: ops.RemoveEvent) -> None:
        self._leaving = True
        teardown(self.recipe, self._facts, self._ports())

    def _on_collect_status(self, event: ops.CollectStatusEvent) -> None:
        if self._leaving:
            return
        report = self._report or evaluate(self.recipe, self._facts, self._ports())
        for status in statuses(report, self._me, has_workload=bool(self.meta.containers)):
            event.add_status(status)

    def _on_action(self, event: ops.ActionEvent) -> None:
        action = self._actions[event.handle.kind.removesuffix("_action").replace("_", "-")]
        if not self._me.leader:
            event.fail("This action can only run on the leader unit")
            return
        report = self._run(
            rotate=[action.rotates] if action.rotates else [],
            rerun=[action.reruns] if action.reruns else [],
        )
        self._answer(event, action, report)

    def _answer(self, event: ops.ActionEvent, action: Action, report: Report) -> None:
        open_points = "; ".join((*report.blocked, *report.waiting))
        if action.rotates and action.rotates not in self._secrets.written:
            event.fail(f"Did not rotate {action.rotates}: {open_points or 'nothing to rotate'}")
            return
        if action.reruns and self._ports()[Memory].get(action.reruns) is None:
            if not open_points:
                event.fail(f"Nothing to run: no gene wants {action.reruns} now")
                return
            event.set_results({"result": f"Will run as soon as possible: {open_points}"})
            return
        result = f"Done, still open: {open_points}" if open_points else "Done"
        event.set_results({"result": result})

    def _on_plain_action(self, event: ops.ActionEvent) -> None:
        name = event.handle.kind.removesuffix("_action").replace("_", "-")
        self.plain_actions[name](self, event)

    def _run(self, *, rotate: Iterable[str] = (), rerun: Iterable[str] = ()) -> Report:
        self._report = run(self.recipe, self._facts, self._ports(), rotate=rotate, rerun=rerun)
        if self._me.leader:
            self._secrets.sync_policies()
        return self._report

    def _due_for_rotation(self, event: ops.EventBase) -> list[str]:
        if not isinstance(event, ops.SecretRotateEvent):
            return []
        ours = {credential.label for credential in self.recipe.credentials}
        return [label for label in [event.secret.label] if label in ours]

    def _ports(self) -> dict[type, Any]:
        if self._all_ports is None:
            self._all_ports = real_ports(self, self._secrets, self.memory_storage)
        return self._all_ports
