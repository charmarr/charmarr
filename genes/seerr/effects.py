# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from pydantic import SecretStr

from arrna.contract import Phase
from arrna.effects import ContainerEffect, Effect
from genes.seerr.facts import Manager, ManagerServer, SeerrApi


class SettingsJson(ContainerEffect):
    """The API key in settings.json is this one. Everything else in it is left alone.

    Seerr writes the file when it first starts, so until then there is nothing to edit.
    """

    phase = Phase.FILES

    path: str
    api_key: SecretStr
    uid: int
    gid: int

    @property
    def key(self) -> str:
        return f"{self.container}:{self.path}"


class SetUpWithJellyfin(Effect):
    """Seerr is set up against Jellyfin, with the administrator's login. First-run setup only."""

    phase = Phase.API

    api: SeerrApi
    hostname: str
    port: int
    use_ssl: bool
    username: SecretStr
    password: SecretStr

    @property
    def key(self) -> str:
        return "jellyfin-setup"


class ManagerServers(Effect):
    """Seerr knows these servers of one kind of media manager, by name.

    With `prune`, servers not listed are removed, also those added in Seerr's UI.
    """

    phase = Phase.API

    api: SeerrApi
    manager: Manager
    servers: tuple[ManagerServer, ...]
    prune: bool

    @property
    def key(self) -> str:
        return self.manager
