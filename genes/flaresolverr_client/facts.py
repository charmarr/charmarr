# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from pydantic import BaseModel

from arrna.contract import Phase
from arrna.effects import Effect
from genes.arr_app.facts import ArrApi


class FlareSolverrData(BaseModel):
    """What FlareSolverr publishes. Fields as in charmarr-lib."""

    url: str


class FlareProxy(Effect):
    """FlareSolverr at `url` is an indexer proxy in the app, for indexers with its tag."""

    phase = Phase.API

    api: ArrApi
    url: str = ""
    """Not read when the proxy is to be removed."""
