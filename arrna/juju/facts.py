# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Turns what Juju knows into base facts."""

from collections.abc import Callable, Iterator, Mapping
from typing import Any, get_args

import ops
from pydantic import ValidationError
from pydantic.fields import FieldInfo

from arrna._peers import gather_peers
from arrna._recipe import Recipe
from arrna.contract import (
    Blocked,
    ConfigSecret,
    Containers,
    Endpoints,
    Fact,
    Identity,
    Need,
    Offer,
    Peers,
    Settings,
)
from arrna.juju.secrets import read_shared

DATA_KEY = "config"


class JujuFacts(Mapping[type[Fact], Fact]):
    """The base facts, each read when it is first asked for."""

    def __init__(
        self, charm: ops.CharmBase, recipe: Recipe, libraries: Mapping[str, ops.Object]
    ) -> None:
        self._charm = charm
        self._known: dict[type[Fact], Fact] = {}
        self._readers: dict[type[Fact], Callable[[], Fact]] = {
            Identity: self._identity,
            Containers: self._containers,
            Endpoints: self._endpoints,
        }
        for kind in recipe.settings:
            self._readers[kind] = lambda kind=kind: read_settings(charm, kind)
        for need in recipe.needs:
            self._readers[Peers[need.model]] = lambda need=need: self._peers(need)
        for kind, offer in recipe.offers.items():
            self._readers[kind] = lambda offer=offer: _read_offer(offer, libraries)

    def __getitem__(self, kind: type[Fact]) -> Fact:
        if kind not in self._known:
            self._known[kind] = self._readers[kind]()
        return self._known[kind]

    def __contains__(self, kind: object) -> bool:
        return kind in self._readers

    def __iter__(self) -> Iterator[type[Fact]]:
        return iter(self._readers)

    def __len__(self) -> int:
        return len(self._readers)

    def _identity(self) -> Identity:
        app, model = self._charm.app, self._charm.model.name
        return Identity(
            app=app.name,
            model=model,
            unit=self._charm.unit.name,
            leader=self._charm.unit.is_leader(),
            planned_units=app.planned_units(),
            service_host=f"{app.name}.{model}.svc.cluster.local",
        )

    def _containers(self) -> Containers:
        containers = self._charm.unit.containers
        return Containers(
            reachable=frozenset(name for name, c in containers.items() if c.can_connect())
        )

    def _endpoints(self) -> Endpoints:
        return Endpoints(
            related={
                endpoint: tuple(
                    sorted(r.app.name for r in active_relations(self._charm, endpoint))
                )
                for endpoint in self._charm.meta.relations
            }
        )

    def _peers(self, need: Need) -> Peers | Blocked:
        published = [
            (relation.app.name, relation.data[relation.app].get(DATA_KEY))
            for relation in active_relations(self._charm, need.endpoint)
        ]
        return gather_peers(need, published, lambda i: read_shared(self._charm.model, i))


def active_relations(charm: ops.CharmBase, endpoint: str) -> list[ops.Relation]:
    """Return the relations of an endpoint, without one that is just being removed.

    Ops types `app` as always set, but Juju may not know it yet, and then ops refuses reads.
    """
    relations = charm.model.relations[endpoint]
    return [r for r in relations if r.active and r.app is not None]  # pyright: ignore[reportUnnecessaryComparison]


def _read_offer(offer: Offer, libraries: Mapping[str, ops.Object]) -> Fact:
    assert offer.read is not None
    return offer.read(libraries[offer.endpoint])


def option_name(field: str) -> str:
    return field.replace("_", "-")


def read_settings(charm: ops.CharmBase, kind: type[Settings]) -> Settings | Blocked:
    values: dict[str, Any] = {}
    for name, field in kind.model_fields.items():
        option = option_name(name)
        value = charm.config.get(option)
        if value is None:
            continue
        if _is_secret(field):
            if not value:
                continue
            secret_id = value.id if isinstance(value, ops.Secret) else str(value)
            content = read_shared(charm.model, secret_id) if secret_id else None
            if content is None:
                return Blocked(
                    reason=f"Cannot read the secret in option {option}. "
                    f"Grant it to {charm.app.name}"
                )
            values[name] = {"content": content}
        else:
            values[name] = value
    try:
        return kind.model_validate(values)
    except ValidationError as e:
        return Blocked(reason=_explain(kind, e))


def _is_secret(field: FieldInfo) -> bool:
    return ConfigSecret in (field.annotation, *get_args(field.annotation))


def _explain(kind: type[Settings], error: ValidationError) -> str:
    first = error.errors(include_input=False, include_url=False)[0]
    message = first["msg"].removeprefix("Value error, ")
    if not first["loc"]:
        return f"Invalid config: {message}"
    name = str(first["loc"][0])
    if _is_secret(kind.model_fields[name]):
        return f"Invalid secret in option {option_name(name)}"
    return f"Invalid option {option_name(name)}: {message}"
