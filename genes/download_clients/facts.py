# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, model_validator

from arrna.contract import Phase
from arrna.effects import Effect
from genes.arr_app.facts import ArrApi


class DownloadClientData(BaseModel):
    """What a download client publishes. Fields as in charmarr-lib."""

    api_url: str
    api_key_secret_id: str | None = None
    credentials_secret_id: str | None = None
    client: Literal["qbittorrent", "sabnzbd"]
    client_type: Literal["torrent", "usenet"]
    instance_name: str
    base_path: str | None = None

    @model_validator(mode="after")
    def one_way_to_log_in(self) -> "DownloadClientData":
        if (self.api_key_secret_id is None) == (self.credentials_secret_id is None):
            raise ValueError("Give exactly one of api_key_secret_id and credentials_secret_id")
        return self


class DownloadClientRequest(BaseModel):
    """What this app publishes to download clients."""

    manager: str
    instance_name: str


class DownloadClients(Effect):
    """The download clients in the app, by name.

    With `prune`, clients not listed are removed. Without it, only listed ones change.
    """

    phase = Phase.API

    api: ArrApi
    clients: Mapping[str, Mapping[str, Any]]
    prune: bool
