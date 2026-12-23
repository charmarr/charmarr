# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Gathers facts, runs genes, applies effects, and repeats until nothing changes."""

import json
import logging
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

from pydantic import BaseModel

from arrna._fingerprint import fingerprint
from arrna._pod import pod_is_current
from arrna._recipe import BuiltGene, Call, Param, Provider, Recipe, build_recipe
from arrna.contract import (
    Absent,
    Active,
    AnyEffect,
    Blocked,
    Conflict,
    Containers,
    Credential,
    Desired,
    Effect,
    EffectFailed,
    Fact,
    Failure,
    Gene,
    Identity,
    Once,
    Phase,
    Previous,
    RecipeError,
    Report,
    Status,
    Unknown,
    Waiting,
)
from arrna.handlers import HANDLERS
from arrna.ports import Clock, Kube, Memory, PortError, Secrets

logger = logging.getLogger(__name__)

MAX_PASSES = 4

_HALTING = frozenset({Phase.KUBE, Phase.FILES, Phase.SERVICES})

type BaseFacts = Mapping[type[Fact], Fact]
type Ports = Mapping[type, Any]


def build(genes: Iterable[Gene]) -> Recipe:
    """Check the genes and wire them together. Raises RecipeError."""
    return build_recipe(genes, HANDLERS)


def run(
    recipe: Recipe,
    base: BaseFacts,
    ports: Ports,
    *,
    rotate: Iterable[str] = (),
    rerun: Iterable[str] = (),
) -> Report:
    """Make everything true that can be made true now. Never waits.

    `base` maps each base fact type to its value, which may be Unknown or Blocked.
    `rotate` names credentials to replace, `rerun` names Once effects to repeat.
    """
    return _Run(recipe, base, ports, rotate=set(rotate)).converge(rerun)


def evaluate(recipe: Recipe, base: BaseFacts, ports: Ports) -> Report:
    """Report the status without changing anything."""
    return _Run(recipe, base, ports, read_only=True).look()


def teardown(recipe: Recipe, base: BaseFacts, ports: Ports) -> Report:
    """Apply only what the genes' teardown functions want, once."""
    return _Run(recipe, base, ports, read_only=True).tear_down()


class _Item(BaseModel):
    """One merged effect and the genes that want it."""

    wanted: AnyEffect
    genes: tuple[str, ...]

    @property
    def effect(self) -> Effect:
        return self.wanted if isinstance(self.wanted, Effect) else self.wanted.effect

    @property
    def label(self) -> str:
        name = type(self.effect).__name__
        return f"{name}({self.effect.key})" if self.effect.key else name


class _Outcome(BaseModel):
    changed: bool = False
    look_again: bool = False
    halted: bool = False


class _Pass:
    """The facts of one pass. Each is worked out at most once, and only if asked for."""

    def __init__(self, run: "_Run") -> None:
        self._run = run
        self._facts: dict[type, Fact] = {}
        self.wrote_credential = False

    def fact(self, kind: type) -> Fact:
        if kind not in self._facts:
            self._facts[kind] = self._resolve(kind)
        return self._facts[kind]

    def arguments(self, call: Call, previous: Fact | None = None) -> dict[str, Any] | Fact:
        """Return the arguments, or the Unknown or Blocked fact that prevents the call."""
        found: dict[str, Any] = {}
        missing: list[Fact] = []
        for param in call.params:
            if param.is_port:
                found[param.name] = self._run.port(param.type, call)
                continue
            if previous is not None and issubclass(param.type, Previous):
                value = previous
            else:
                value = self.fact(param.type)
            found[param.name] = value
            if _stops(param, value):
                missing.append(value)
        if missing:
            return next((m for m in missing if isinstance(m, Blocked)), missing[0])
        return found

    def _resolve(self, kind: type) -> Fact:
        if provider := self._run.recipe.providers.get(kind):
            if provider.credential:
                return self._credential(provider, provider.credential)
            return self._provided(provider.call)
        if kind not in self._run.base:
            raise RecipeError(f"No value was supplied for the base fact {kind.__name__}")
        return self._run.base[kind]

    def _provided(self, call: Call, previous: Fact | None = None) -> Fact:
        arguments = self.arguments(call, previous)
        if isinstance(arguments, Fact):
            return arguments
        try:
            return call.function(**arguments)
        except (PortError, EffectFailed) as e:
            return Blocked(reason=str(e)) if e.needs_human else Unknown(reason=str(e))

    def _credential(self, provider: Provider, credential: Credential) -> Fact:
        secrets: Secrets = self._run.port(Secrets, provider.call)
        content = secrets.read(credential.label)
        current = credential.fact.from_content(content) if content is not None else None
        rotating = credential.label in self._run.rotate
        if current is not None and not rotating:
            return current
        if self._run.read_only or not self._run.me.leader:
            return current or Unknown(reason=f"Waiting for {credential.label}")

        created = self._provided(provider.call, Previous[credential.fact](value=current))
        if not isinstance(created, credential.fact):
            if current is None:
                return created
            self._run.fail(
                provider.call.gene,
                f"rotate {credential.label}",
                getattr(created, "reason", ""),
                needs_human=isinstance(created, Blocked),
            )
            self._run.rotate.discard(credential.label)
            return current
        secrets.write(credential.label, created.to_content())
        self._run.rotate.discard(credential.label)
        self.wrote_credential = True
        logger.info("%s secret %s", "Rotated" if current else "Created", credential.label)
        return created


def _stops(param: Param, value: Fact) -> bool:
    return (isinstance(value, Unknown) and not param.takes_unknown) or (
        isinstance(value, Blocked) and not param.takes_blocked
    )


class _Run:
    def __init__(
        self,
        recipe: Recipe,
        base: BaseFacts,
        ports: Ports,
        *,
        rotate: set[str] | None = None,
        read_only: bool = False,
    ) -> None:
        self.recipe = recipe
        self.base = base
        self.rotate = rotate or set()
        self.read_only = read_only
        self._ports = ports
        me = base.get(Identity)
        if not isinstance(me, Identity):
            raise RecipeError("The base fact Identity is always required")
        self.me = me
        containers = base.get(Containers)
        self._reachable = (
            containers.reachable if isinstance(containers, Containers) else frozenset()
        )
        self._failures: dict[tuple[str, str], Failure] = {}
        self._stopped: set[str] = set()
        self._outdated = False
        self._statuses: list[Status] = []
        self._unreachable: list[str] = []
        unknown = self.rotate - {c.label for c in recipe.credentials}
        if unknown:
            raise RecipeError(f"Cannot rotate unknown credentials: {', '.join(sorted(unknown))}")

    # --- entry points

    def converge(self, rerun: Iterable[str]) -> Report:
        for name in rerun:
            self._memory().forget(name)

        changed = False
        for number in range(1, MAX_PASSES + 1):
            outcome = self._one_pass()
            changed |= outcome.changed
            if outcome.halted or not outcome.look_again:
                return self._report(changed, passes=number, settled=not outcome.halted)
        logger.error("Still changing after %d passes, two genes may be fighting", MAX_PASSES)
        return self._report(changed, passes=MAX_PASSES, settled=False)

    def look(self) -> Report:
        items = self._decide(_Pass(self))
        for item in items:
            self._check_container(item.effect)
        self._pod_outdated(items)
        return self._report(False, passes=0, settled=True)

    def tear_down(self) -> Report:
        facts = _Pass(self)
        items = _merge(self._wanted(facts, g.name, g.teardown) for g in self._active_genes())
        outcome = _Outcome()
        for phase in Phase:
            self._apply_phase(phase, items, outcome)
        return self._report(outcome.changed, passes=1, settled=not self._failures)

    # --- one pass

    def _one_pass(self) -> _Outcome:
        facts = _Pass(self)
        if self.me.leader:
            for credential in self.recipe.credentials:
                if credential.label in self.rotate:
                    facts.fact(credential.fact)
        items = self._decide(facts)

        outcome = _Outcome(changed=facts.wrote_credential, look_again=facts.wrote_credential)
        app_disturbed = False
        for phase in Phase:
            if phase is Phase.API and app_disturbed:
                break
            before = outcome.look_again
            outcome.look_again = False
            failed = self._apply_phase(phase, items, outcome)
            app_disturbed |= phase in _HALTING and outcome.look_again
            outcome.look_again |= before
            if failed and phase in _HALTING:
                outcome.halted = True
                break
            if phase is Phase.KUBE and self._pod_outdated(items):
                outcome.halted = True
                break
        return outcome

    def _decide(self, facts: _Pass) -> list[_Item]:
        self._statuses = []
        self._unreachable = []
        return _merge(self._wanted(facts, gene.name, gene.decide) for gene in self._active_genes())

    def _active_genes(self) -> tuple[BuiltGene, ...]:
        return tuple(g for g in self.recipe.genes if self.me.leader or g.every_unit)

    def _wanted(
        self, facts: _Pass, gene: str, calls: tuple[Call, ...]
    ) -> tuple[str, list[AnyEffect]]:
        effects: list[AnyEffect] = []
        for call in calls:
            arguments = facts.arguments(call)
            result = arguments if isinstance(arguments, Fact) else call.function(**arguments)
            match result:
                case Desired():
                    effects += result.effects
                    if result.status:
                        self._statuses.append(result.status)
                case Unknown():
                    self._statuses.append(Waiting(reason=result.reason))
                case Blocked():
                    self._statuses.append(result)
                case _:
                    raise RecipeError(f"{call.label} returned a {type(result).__name__}")
        return gene, effects

    def _pod_outdated(self, items: list[_Item]) -> bool:
        if not any(item.effect.shapes_pod for item in items):
            return False
        try:
            self._outdated = not pod_is_current(self._ports[Kube], self.me)
        except PortError as e:
            self._statuses.append(Waiting(reason=str(e)))
            return True
        if self._outdated:
            self._statuses.append(Waiting(reason="Waiting for the pod to restart"))
        return self._outdated

    def _check_container(self, effect: Effect) -> bool:
        container = effect.runs_in
        if container is None or container in self._reachable:
            return True
        self._unreachable.append(f"Waiting for container {container}")
        return False

    # --- applying

    def _apply_phase(self, phase: Phase, items: list[_Item], outcome: _Outcome) -> bool:
        """Return True if anything in this phase failed."""
        mine = [item for item in items if item.effect.phase is phase]
        # Last, as the pod may restart at once and read the rest, such as a ConfigMap it mounts.
        mine.sort(key=lambda item: item.effect.shapes_pod)
        failures = len(self._failures)
        done: set[type[Effect]] = set()
        for item in mine:
            kind = type(item.effect)
            if kind.collected:
                if kind in done:
                    continue
                done.add(kind)
                group = [i for i in mine if type(i.effect) is kind]
            else:
                group = [item]
            self._apply(kind, group, outcome)
        return len(self._failures) > failures

    def _apply(self, kind: type[Effect], group: list[_Item], outcome: _Outcome) -> None:
        genes = tuple(dict.fromkeys(gene for item in group for gene in item.genes))
        if self._stopped.issuperset(genes):
            return
        if not self._check_container(group[0].effect):
            return
        label = kind.__name__ if kind.collected else group[0].label
        try:
            changed = self._handle(kind, group)
        except (EffectFailed, PortError) as e:
            for gene in genes:
                self.fail(gene, label, str(e), needs_human=e.needs_human)
            self._stopped.update(genes)
            return
        if changed:
            logger.info("Applied %s", label)
            outcome.changed = True
            outcome.look_again |= not kind.inert

    def _handle(self, kind: type[Effect], group: list[_Item]) -> bool:
        handler = self.recipe.handlers.get(kind)
        if handler is None:
            raise RecipeError(f"Nothing handles {kind.__name__}, wanted by {group[0].genes[0]}")
        if kind.collected:
            if any(isinstance(i.wanted, Once) for i in group):
                raise RecipeError(f"{kind.__name__} is collected, it cannot be used in Once")
            present = tuple(i.effect for i in group if isinstance(i.wanted, Effect))
            absent = tuple(i.effect for i in group if isinstance(i.wanted, Absent))
            return bool(handler.apply.function(present, absent, **self._inputs(handler.apply)))

        item = group[0]
        if isinstance(item.wanted, Absent):
            if handler.remove is None:
                raise RecipeError(f"{kind.__name__} cannot be removed, its handler has no remove")
            return bool(handler.remove.function(item.effect, **self._inputs(handler.remove)))
        if isinstance(item.wanted, Once):
            return self._apply_once(item.wanted, handler.apply)
        return bool(handler.apply.function(item.effect, **self._inputs(handler.apply)))

    def _apply_once(self, once: Once, call: Call) -> bool:
        memory = self._memory()
        clock: Clock = self.port(Clock, call)
        digest = fingerprint(once.inputs)
        if (saved := memory.get(once.name)) and _still_valid(saved, once, digest, clock.now()):
            return False
        changed = bool(call.function(once.effect, **self._inputs(call)))
        memory.set(once.name, json.dumps({"inputs": digest, "at": clock.now().isoformat()}))
        return changed

    def _inputs(self, call: Call) -> dict[str, Any]:
        return {p.name: self.port(p.type, call) if p.is_port else self.me for p in call.params}

    # --- helpers

    def port(self, kind: type, call: Call) -> Any:
        if kind not in self._ports:
            raise RecipeError(f"{call.label} needs the port {kind.__name__}, which is missing")
        return self._ports[kind]

    def _memory(self) -> Memory:
        if Memory not in self._ports:
            raise RecipeError("Once needs a config volume to remember what it did")
        return self._ports[Memory]

    def fail(self, gene: str, effect: str, reason: str, *, needs_human: bool = False) -> None:
        logger.warning("%s: %s failed: %s", gene, effect, reason)
        self._failures[(gene, effect)] = Failure(
            gene=gene, effect=effect, reason=reason, needs_human=needs_human
        )

    def _report(self, changed: bool, *, passes: int, settled: bool) -> Report:
        failures = tuple(self._failures.values())
        blocked = [s.reason for s in self._statuses if isinstance(s, Blocked)]
        blocked += [f.reason for f in failures if f.needs_human]
        # An unreachable container explains most other waits, so it comes first.
        waiting = [*self._unreachable]
        waiting += [s.reason for s in self._statuses if isinstance(s, Waiting)]
        waiting += [f.reason for f in failures if not f.needs_human]
        active = [s.message for s in self._statuses if isinstance(s, Active)]
        return Report(
            blocked=tuple(dict.fromkeys(blocked)),
            waiting=tuple(dict.fromkeys(waiting)),
            active=tuple(dict.fromkeys(active)),
            failures=failures,
            changed=changed,
            settled=settled,
            pod_outdated=self._outdated,
            passes=passes,
        )


def _still_valid(saved: str, once: Once, digest: str, now: datetime) -> bool:
    try:
        record = json.loads(saved)
        same = record["inputs"] == digest
        at = datetime.fromisoformat(record["at"])
    except (ValueError, KeyError, TypeError):
        return False
    return same and (once.max_age is None or now - at < once.max_age)


def _merge(wanted: Iterable[tuple[str, list[AnyEffect]]]) -> list[_Item]:
    """Combine equal effects, in recipe order. Raises Conflict if two disagree."""
    items: dict[tuple[type[Effect], str], _Item] = {}
    pairs = [(gene, effect) for gene, effects in wanted for effect in effects]
    for gene, effect in pairs:
        item = _Item(wanted=effect, genes=(gene,))
        identity = (type(item.effect), item.effect.key)
        other = items.get(identity)
        if other is None:
            items[identity] = item
        elif _agree(other.wanted, effect):
            other.genes = tuple(dict.fromkeys((*other.genes, gene)))
        else:
            raise Conflict(f"{other.genes[0]} and {gene} want different things for {item.label}")
    return list(items.values())


def _agree(one: AnyEffect, two: AnyEffect) -> bool:
    if isinstance(one, Absent) and isinstance(two, Absent):
        return True
    return one == two
