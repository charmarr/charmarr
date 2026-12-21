# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import logging
from collections.abc import Mapping
from typing import Any

from arrna import fingerprint
from arrna.ports import Http, Memory
from genes.download_clients.facts import DownloadClients

logger = logging.getLogger(__name__)

# What tells whether a client must be updated, next to its fields.
_COMPARED = ("enable", "protocol", "implementation", "configContract")
# What the app shows in place of a stored secret.
_MASK = "********"


def download_clients(effect: DownloadClients, http: Http, memory: Memory) -> bool:
    api = effect.api
    current = {item["name"]: item for item in api.call(http, "GET", "/downloadclient")}
    changed = False
    for name, item in current.items():
        if name not in effect.clients and effect.prune:
            logger.info("Removing download client %s", name)
            api.call(http, "DELETE", f"/downloadclient/{item['id']}")
            memory.forget(_written(name))
            changed = True
    for name, wanted in effect.clients.items():
        item = current.get(name)
        # The app masks secrets, so only this tells whether one has changed since.
        version = fingerprint(wanted)
        if item is None:
            logger.info("Adding download client %s", name)
            api.call(http, "POST", "/downloadclient", dict(wanted))
        elif _differs(item, wanted) or memory.get(_written(name)) != version:
            logger.info("Updating download client %s", name)
            api.call(http, "PUT", f"/downloadclient/{item['id']}", {**wanted, "id": item["id"]})
        else:
            continue
        memory.set(_written(name), version)
        changed = True
    return changed


def _written(name: str) -> str:
    return f"download-client/{name}"


def _differs(current: Mapping[str, Any], wanted: Mapping[str, Any]) -> bool:
    if any(current.get(key) != wanted.get(key) for key in _COMPARED):
        return True
    fields = {field["name"]: field.get("value") for field in current.get("fields", [])}
    return any(
        fields.get(field["name"]) not in (field["value"], _MASK) for field in wanted["fields"]
    )
