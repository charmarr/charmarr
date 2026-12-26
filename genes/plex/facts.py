# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import re
from xml.etree import ElementTree

from pydantic import SecretStr

from arrna import Fact, Settings
from arrna.ports import Http, PortError

CONTAINER = "plex"
EXPORTER = "plex-exporter"
PORT = 32400
DATA_DIR = "/config/Library/Application Support"
PREFERENCES = f"{DATA_DIR}/Plex Media Server/Preferences.xml"


class PlexSettings(Settings):
    timezone: str = "Etc/UTC"
    claim_token: SecretStr = SecretStr("")
    """From plex.tv/claim. Used once, and only while the server is unclaimed."""


class Preferences(Fact):
    """Plex's Preferences.xml, which holds the server's identity and its plex.tv login."""

    text: SecretStr | None = None
    """None before Plex has started for the first time."""

    def _find(self, attribute: str) -> str | None:
        if self.text is None:
            return None
        found = re.search(rf'{attribute}="([^"]+)"', self.text.get_secret_value())
        return found.group(1) if found else None

    @property
    def machine_id(self) -> str | None:
        return self._find("ProcessedMachineIdentifier")

    @property
    def online_token(self) -> str | None:
        return self._find("PlexOnlineToken")

    @property
    def connections(self) -> tuple[str, ...]:
        if self.text is None:
            return ()
        found = re.search(r'customConnections="([^"]*)"', self.text.get_secret_value())
        urls = found.group(1).split(",") if found else []
        return tuple(url.strip() for url in urls if url.strip())


class PlexUp(Fact):
    """Plex answers on its identity endpoint."""


class PlexToken(Fact):
    """The server's plex.tv token. It exists once the server is claimed, and Plex takes it as login."""

    value: SecretStr


class PlexApi(Fact):
    url: str
    token: SecretStr

    def call(self, http: Http, method: str, path: str) -> str:
        """Return the body. Raise PortError for an error status."""
        response = http.request(
            method,
            f"{self.url}{path}",
            headers={"X-Plex-Token": self.token.get_secret_value(), "Accept": "application/xml"},
        )
        if response.status >= 400:
            raise PortError(f"{method} {path.split('?')[0]} answered {response.status}")
        return response.body


class Sections(Fact):
    """The folders Plex already has libraries for."""

    paths: tuple[str, ...] = ()

    @classmethod
    def parse(cls, xml: str) -> "Sections":
        try:
            root = ElementTree.fromstring(xml)
        except ElementTree.ParseError:
            raise PortError("The library list is not XML") from None
        found = (loc.get("path", "") for loc in root.findall(".//Directory/Location"))
        return cls(paths=tuple(sorted(set(found))))
