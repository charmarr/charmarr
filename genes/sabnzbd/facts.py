# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from typing import Any
from urllib.parse import urlencode

from pydantic import SecretStr

from arrna import CredentialFact, Fact, Settings
from arrna.ports import Http, PortError


class SabKey(CredentialFact):
    api_key: SecretStr


class SabSettings(Settings):
    timezone: str = "Etc/UTC"
    host_whitelist: str = ""
    """Extra hosts SABnzbd answers to, or `*` for any."""
    log_level: str = "info"
    """Accepted as before, though the charm has never passed it on to SABnzbd."""


class SabApi(Fact):
    """SABnzbd answers on its API with our key."""

    url: str
    key: SecretStr

    def call(self, http: Http, mode: str, **params: str) -> Any:
        """Return the answer's JSON. Raise PortError if SABnzbd refuses."""
        query = urlencode(
            {"apikey": self.key.get_secret_value(), "mode": mode, "output": "json", **params}
        )
        response = http.request("GET", f"{self.url}/api?{query}")
        if response.status >= 400:
            raise PortError(f"{mode} answered {response.status}")
        try:
            data = response.data()
        except ValueError:
            raise PortError(f"{mode} did not answer with JSON") from None
        if isinstance(data, dict) and data.get("status") is False:
            raise PortError(f"{mode} was refused: {data.get('error', 'no reason given')}")
        return data


class QueueItem(Fact):
    title: str = ""
    status: str = ""
    category: str = ""
    size: float = 0
    left: float = 0
    """Both in bytes."""


class Queue(Fact):
    """What SABnzbd is downloading now."""

    items: tuple[QueueItem, ...] = ()
