# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from pydantic import SecretStr

from arrna.contract import Phase
from arrna.effects import ContainerEffect


class ConfigXml(ContainerEffect):
    """These settings in the app's config.xml. Everything else in it is left alone."""

    phase = Phase.FILES

    path: str
    api_key: SecretStr
    url_base: str | None
    port: int
    log_level: str
    uid: int
    gid: int
    bind_address: str = "*"

    @property
    def key(self) -> str:
        return f"{self.container}:{self.path}"
