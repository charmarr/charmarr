# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Compares a recipe with charmcraft.yaml. For tests, not used by a running charm."""

from collections.abc import Collection, Iterable, Mapping
from typing import Any

from arrna.contract import Gene
from arrna.engine import build
from arrna.juju.facts import option_name

ENDPOINT_SECTIONS = ("provides", "requires", "peers")


def manifest_problems(
    genes: Iterable[Gene], manifest: Mapping[str, Any], *, actions: Collection[str] = ()
) -> list[str]:
    """Return everything only one side knows about. `actions` are those passed to `express`."""
    recipe = build(genes)
    source = recipe.source
    options = {option_name(n) for settings in recipe.settings for n in settings.model_fields}
    options |= {c.rotation for c in recipe.credentials if c.rotation}
    options |= {option for gene in source for offer in gene.offers for option in offer.options}
    endpoints = {need.endpoint for need in recipe.needs}
    endpoints |= {offer.endpoint for gene in source for offer in gene.offers}
    endpoints |= {endpoint for gene in source for endpoint in gene.endpoints}
    used = {
        "endpoint": endpoints,
        "container": {name for gene in source for name in gene.containers},
        "storage": {name for gene in source for name in gene.storages},
        "config option": options,
        "action": {action.name for gene in source for action in gene.actions} | set(actions),
    }
    declared = {
        "endpoint": _endpoints(manifest).keys(),
        "container": _names(manifest.get("containers")),
        "storage": _names(manifest.get("storage")),
        "config option": _names((manifest.get("config") or {}).get("options")),
        "action": _names(manifest.get("actions")),
    }
    problems = []
    for what, names in used.items():
        problems += [f"{what} {n} is not in the manifest" for n in sorted(names - declared[what])]
        problems += [f"{what} {n} is not used by a gene" for n in sorted(declared[what] - names)]
    return problems


def removed_endpoints(
    released: Mapping[str, Any], manifest: Mapping[str, Any], *, allowed: Collection[str] = ()
) -> list[str]:
    """Return endpoints that existing deployments would lose, unless `allowed`."""
    before, now = _endpoints(released), _endpoints(manifest)
    return sorted(
        name
        for name, interface in before.items()
        if now.get(name) != interface and name not in allowed
    )


def _endpoints(manifest: Mapping[str, Any]) -> dict[str, tuple[str, str]]:
    return {
        name: (section, endpoint["interface"])
        for section in ENDPOINT_SECTIONS
        for name, endpoint in (manifest.get(section) or {}).items()
    }


def _names(section: Mapping[str, Any] | None) -> set[str]:
    return set(section or {})
