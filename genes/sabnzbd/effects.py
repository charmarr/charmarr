# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from collections.abc import Mapping

from pydantic import SecretStr

from arrna.contract import Effect, Phase
from arrna.effects import ContainerEffect
from genes.sabnzbd.facts import SabApi


class SabIni(ContainerEffect):
    """These keys in sabnzbd.ini's `[misc]` section. Everything else in it is left alone."""

    phase = Phase.FILES

    path: str
    service: str
    api_key: SecretStr
    url_base: str | None
    host_whitelist: str
    port: int
    uid: int
    gid: int

    @property
    def key(self) -> str:
        return f"{self.container}:{self.path}"


class SabConfig(Effect):
    """The download folders and categories in SABnzbd. Categories not listed are left alone."""

    phase = Phase.API

    api: SabApi
    folders: Mapping[str, str]
    categories: Mapping[str, str]

    @property
    def key(self) -> str:
        return "sabnzbd-config"
