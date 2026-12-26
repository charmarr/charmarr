# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from arrna.ports import Http, Memory
from genes.download_clients.facts import DownloadClients

# What tells whether a client must be updated, next to its fields.
_COMPARED = ("enable", "protocol", "implementation", "configContract")


def download_clients(effect: DownloadClients, http: Http, memory: Memory) -> bool:
    return effect.api.sync_items(
        http,
        memory,
        path="/downloadclient",
        kind="download-client",
        wanted=effect.clients,
        prune=effect.prune,
        compared=_COMPARED,
    )
