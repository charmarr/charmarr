# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from typing import Literal

from pydantic import SecretStr

from arrna.contract import Effect, Phase
from arrna.effects import ContainerEffect
from genes.plex.facts import PlexApi


class InternalUrl(ContainerEffect):
    """Plex lists this URL among its connections, so clients inside the cluster find it."""

    phase = Phase.FILES

    path: str
    url: str

    @property
    def key(self) -> str:
        return f"{self.container}:{self.path}"


class ClaimServer(Effect):
    """The server is linked to the plex.tv account the token belongs to."""

    phase = Phase.API

    container: str
    path: str
    token: SecretStr

    @property
    def key(self) -> str:
        return "plex-claim"

    @property
    def runs_in(self) -> str | None:
        return self.container


class CreateLibrary(Effect):
    phase = Phase.API

    api: PlexApi
    name: str
    kind: Literal["movies", "shows"]
    path: str

    @property
    def key(self) -> str:
        return self.path
