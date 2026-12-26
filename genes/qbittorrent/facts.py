# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import logging
from typing import Any

from pydantic import SecretStr

from arrna import CredentialFact, Fact, Settings
from arrna.ports import Http, PortError

logger = logging.getLogger(__name__)

CONTAINER = "qbittorrent"
SERVICE = "qbittorrent"
EXPORTER = "qbittorrent-exporter"
PORT = 8080
EXPORTER_PORT = 8090
CONFIG = "/config"
CONFIG_FILE = f"{CONFIG}/qBittorrent/config/qBittorrent.conf"
LOGIN = "credentials"
USERNAME = "charmarr"
PASSWORD_BYTES = 24
DOWNLOADS = "/data/torrents"


class QBittorrentSettings(Settings):
    timezone: str = "Etc/UTC"
    log_level: str = "info"
    """Declared by the charm, but qBittorrent has no setting for it."""


class Login(CredentialFact):
    username: SecretStr
    password: SecretStr


class QBittorrentApi(Fact):
    """qBittorrent's WebUI answers. Calls from the pod itself need no login."""

    url: str

    def get(self, http: Http, path: str) -> Any:
        response = http.request("GET", f"{self.url}{path}")
        if response.status >= 400:
            raise PortError(f"GET {path} answered {response.status}")
        return response.data()
