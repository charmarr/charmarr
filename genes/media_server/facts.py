# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from typing import Literal

from pydantic import BaseModel

from arrna import Fact, Settings


class MediaServerData(BaseModel):
    """What a media server publishes to request managers. Fields as in charmarr-lib."""

    name: str
    api_url: str
    web_url: str | None = None
    server: Literal["plex", "jellyfin"] | None = None
    credentials_secret_id: str | None = None


class TranscodingSettings(Settings):
    hardware_transcoding: bool = False
    """Give the app the node's GPU, at /dev/dri."""


class Library(BaseModel, frozen=True):
    name: str
    kind: Literal["movies", "shows"]
    path: str


class Libraries(Fact):
    """One library per root folder of each related media manager, in a stable order."""

    libraries: tuple[Library, ...] = ()
