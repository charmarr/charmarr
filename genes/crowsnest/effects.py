# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from arrna import Effect, Phase


class ServeGraph(Effect):
    """The fleet graph, as JSON, is served on `port` on this unit."""

    phase = Phase.SERVICES
    inert = True

    port: int
    graph: str

    @property
    def key(self) -> str:
        return str(self.port)
