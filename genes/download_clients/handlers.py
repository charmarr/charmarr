# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import logging
from collections.abc import Mapping
from typing import Any

from arrna.ports import Http
from genes.download_clients.facts import DownloadClients

logger = logging.getLogger(__name__)

# What tells whether a client must be updated, next to its fields.
_COMPARED = ("enable", "protocol", "implementation", "configContract")


def download_clients(effect: DownloadClients, http: Http) -> bool:
    api = effect.api
    current = {item["name"]: item for item in api.call(http, "GET", "/downloadclient")}
    changed = False
    for name, item in current.items():
        if name not in effect.clients and effect.prune:
            logger.info("Removing download client %s", name)
            api.call(http, "DELETE", f"/downloadclient/{item['id']}")
            changed = True
    for name, wanted in effect.clients.items():
        item = current.get(name)
        if item is None:
            logger.info("Adding download client %s", name)
            api.call(http, "POST", "/downloadclient", dict(wanted))
            changed = True
        elif _differs(item, wanted):
            logger.info("Updating download client %s", name)
            api.call(http, "PUT", f"/downloadclient/{item['id']}", {**wanted, "id": item["id"]})
            changed = True
    return changed


def _differs(current: Mapping[str, Any], wanted: Mapping[str, Any]) -> bool:
    if any(current.get(key) != wanted.get(key) for key in _COMPARED):
        return True
    fields = {field["name"]: field.get("value") for field in current.get("fields", [])}
    return any(fields.get(field["name"]) != field["value"] for field in wanted["fields"])
