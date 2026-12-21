# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from pydantic import SecretStr

from arrna import Settings
from arrna.contract import Phase
from arrna.effects import ContainerEffect


class RecyclarrSettings(Settings):
    trash_profiles: str = ""


class RecyclarrSync(ContainerEffect):
    """Sync these TRaSH Guide templates into the app."""

    phase = Phase.API

    templates: tuple[str, ...]
    url: str
    api_key: SecretStr
