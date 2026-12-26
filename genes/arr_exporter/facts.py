# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from arrna import Fact


class QueueItem(Fact):
    title: str = ""
    status: str = ""
    protocol: str = ""
    size: float = 0
    sizeleft: float = 0


class Queue(Fact):
    """What the app is downloading now."""

    items: tuple[QueueItem, ...] = ()
