# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from pydantic import BaseModel

from arrna import Fact


class Member(BaseModel, frozen=True):
    """A charm in the fleet. `metrics` is what its topology endpoint said, or None."""

    app: str
    model: str
    metrics: str | None


class Fleet(Fact):
    members: tuple[Member, ...] = ()


class SloCatalog(Fact):
    """What happened when the SLO catalogue was handed to sloth. `error` is None if it worked."""

    error: str | None = None
