# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from typing import Literal

from arrna import Fact, Settings
from arrna.contract import Phase
from arrna.effects import Effect
from genes.arr_app.facts import ArrApi

type Variant = Literal["standard", "4k", "anime"]


class LibrarySettings(Settings):
    variant: Variant = "standard"


class Library(Fact):
    """What this instance holds, and where."""

    variant: Variant
    path: str


class RootFolder(Effect):
    """A root folder in the app. Never removed: the user may have added media to it."""

    phase = Phase.API

    api: ArrApi
    path: str

    @property
    def key(self) -> str:
        return self.path
