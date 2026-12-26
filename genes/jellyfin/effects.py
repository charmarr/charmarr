# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from pydantic import SecretStr

from arrna.contract import Phase
from arrna.effects import ContainerEffect
from genes.jellyfin.facts import JellyfinApi
from genes.media_server import Library


class SystemXml(ContainerEffect):
    """Jellyfin's native metrics endpoint is on in system.xml. Everything else in it is left alone.

    Jellyfin writes the file on its first start, so until then there is nothing to edit.
    """

    phase = Phase.FILES

    path: str
    uid: int
    gid: int

    @property
    def key(self) -> str:
        return f"{self.container}:{self.path}"


class CompleteWizard(ContainerEffect):
    """The startup wizard has run, with this administrator. First-run setup only."""

    phase = Phase.API

    username: SecretStr
    password: SecretStr

    @property
    def key(self) -> str:
        return self.container


class SyncLibraries(ContainerEffect):
    """Each library exists in Jellyfin, found by its folder. Existing ones are left alone."""

    phase = Phase.API

    api: JellyfinApi
    libraries: tuple[Library, ...]

    @property
    def key(self) -> str:
        return self.container
