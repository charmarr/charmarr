# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel

from arrna import Settings
from arrna.contract import Phase
from arrna.effects import Effect
from genes.arr_app.facts import ArrApi


class IndexerRequest(BaseModel):
    """What a media manager publishes to its indexer. Fields as in charmarr-lib."""

    api_url: str
    api_key_secret_id: str
    manager: Literal["radarr", "sonarr", "lidarr", "readarr", "whisparr"]
    instance_name: str
    base_path: str | None = None


class IndexerOffer(BaseModel):
    """What this app publishes to its media managers."""

    api_url: str
    api_key_secret_id: str
    indexer: Literal["prowlarr"] = "prowlarr"
    base_path: str | None = None


class ApplicationsSettings(Settings):
    sync_level: Literal["full-sync", "add-remove-only", "disabled"] = "full-sync"
    """What Prowlarr does with the indexers it pushes: everything, only adding and removing, or nothing."""


class Applications(Effect):
    """The connections to media managers in the app, by name.

    With `prune`, connections not listed are removed. Without it, only listed ones change.
    """

    phase = Phase.API

    api: ArrApi
    applications: Mapping[str, Mapping[str, Any]]
    prune: bool


class SyncIndexers(Effect):
    """Push every indexer to every connected media manager again."""

    phase = Phase.API
    inert = True

    api: ArrApi
