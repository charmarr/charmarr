# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from arrna import Effect, Phase


class ResizeClaim(Effect):
    """The claim requests this size. Kubernetes only lets it grow."""

    phase = Phase.KUBE

    name: str
    namespace: str
    size: str

    @property
    def key(self) -> str:
        return f"{self.namespace}/{self.name}"


class FreeVolume(Effect):
    """A released volume forgets its old claim, so a new claim can bind it. The data stays."""

    phase = Phase.KUBE

    name: str

    @property
    def key(self) -> str:
        return self.name
