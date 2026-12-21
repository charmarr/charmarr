# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from arrna import Fact


class IngressUrl(Fact):
    """The URL the ingress charm gave us, if any."""

    url: str | None = None


class UrlBase(Fact):
    """The path the app serves under. None means the root."""

    path: str | None

    @property
    def prefix(self) -> str:
        return self.path or ""
