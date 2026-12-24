# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from arrna.ports import Http, Memory
from genes.applications.facts import Applications, SyncIndexers

# What tells whether an application must be updated, next to its fields.
_COMPARED = ("syncLevel", "implementation", "configContract")


def applications(effect: Applications, http: Http, memory: Memory) -> bool:
    return effect.api.sync_items(
        http,
        memory,
        path="/applications",
        kind="application",
        wanted=effect.applications,
        prune=effect.prune,
        compared=_COMPARED,
    )


def sync_indexers(effect: SyncIndexers, http: Http) -> bool:
    effect.api.call(
        http, "POST", "/command", {"name": "ApplicationIndexerSync", "forceSync": True}
    )
    return True
