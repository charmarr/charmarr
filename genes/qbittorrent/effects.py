# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from collections.abc import Mapping
from typing import Any

from pydantic import SecretStr

from arrna.contract import Phase
from arrna.effects import ContainerEffect
from genes.qbittorrent.facts import QBittorrentApi


class QBittorrentConfig(ContainerEffect):
    """The WebUI login and settings in qBittorrent.conf. Everything else in it is left alone.

    qBittorrent writes its settings back when it stops, so while it runs the file keeps the
    password it has, and `QBittorrentSetup` changes the password through the API.
    """

    phase = Phase.FILES

    path: str
    service: str
    username: str
    password: SecretStr
    uid: int
    gid: int

    @property
    def key(self) -> str:
        return f"{self.container}:{self.path}"


class QBittorrentSetup(ContainerEffect):
    """The login, preferences and categories in the running app, through its API."""

    phase = Phase.API

    api: QBittorrentApi
    path: str
    username: str
    password: SecretStr
    preferences: Mapping[str, Any]
    categories: Mapping[str, str]

    @property
    def key(self) -> str:
        return self.container
