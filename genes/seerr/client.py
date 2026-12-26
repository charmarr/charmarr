# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import logging
from typing import Any
from urllib.parse import urlencode

from arrna.ports import Http, HttpResponse, PortError
from genes.seerr.facts import URL

logger = logging.getLogger(__name__)

# Seerr talks to Jellyfin while it answers, which outlasts a hook's usual timeout.
SLOW = 30


def jellyfin_id(http: Http, api_url: str) -> str | None:
    """Jellyfin's server Id, which it gives without a login. None when it cannot say."""
    try:
        response = http.request("GET", f"{api_url.rstrip('/')}/System/Info/Public")
        found = response.data() if response.status == 200 else None
    except (PortError, ValueError):
        return None
    server_id = found.get("Id") if isinstance(found, dict) else None
    return server_id if isinstance(server_id, str) and server_id else None


class Seerr:
    """Calls to Seerr's API. Most need the key, and Seerr ignores it where they do not."""

    def __init__(self, http: Http, key: str | None = None, url: str = URL) -> None:
        self._http = http
        self._url = f"{url.rstrip('/')}/api/v1"
        self._key = key

    def send(
        self,
        method: str,
        path: str,
        *,
        body: Any = None,
        query: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> HttpResponse:
        """Return the answer, whatever its status."""
        headers = {"X-Api-Key": self._key} if self._key else {}
        url = f"{self._url}{path}" + (f"?{urlencode(query)}" if query else "")
        return self._http.request(method, url, headers=headers, json=body, timeout=timeout)

    def call(
        self,
        method: str,
        path: str,
        *,
        body: Any = None,
        query: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> Any:
        """Return the answer's JSON. Raise PortError for an error status."""
        response = self.send(method, path, body=body, query=query, timeout=timeout)
        if response.status >= 400:
            raise PortError(f"{method} {path} answered {response.status}")
        return response.data() if response.body else {}

    def initialized(self) -> bool:
        """`/auth/me` answers as soon as the administrator exists, which is before setup ends."""
        found = self.call("GET", "/settings/public")
        return bool(found.get("initialized")) if isinstance(found, dict) else False

    def set_up_with_jellyfin(
        self, hostname: str, port: int, use_ssl: bool, username: str, password: str
    ) -> None:
        """Make the administrator, who is a Jellyfin administrator, and record the server.

        Unauthenticated while no Seerr user exists. `serverType` is mandatory: without it Seerr
        answers a bare NO_ADMIN_USER, which reads like a Jellyfin permissions problem.
        """
        self.call(
            "POST",
            "/auth/jellyfin",
            body={
                "username": username,
                "password": password,
                "hostname": hostname,
                "port": port,
                "useSsl": use_ssl,
                "urlBase": "",
                "serverType": 2,
            },
            timeout=SLOW,
        )

    def sync_jellyfin_libraries(self) -> list[dict[str, Any]]:
        """Seerr answers 404 when Jellyfin has no libraries, which is an ordinary state."""
        response = self.send("POST", "/settings/jellyfin/library/sync", timeout=SLOW)
        if response.status == 404:
            return []
        if response.status >= 400:
            raise PortError(f"POST /settings/jellyfin/library/sync answered {response.status}")
        found = response.data() if response.body else []
        return found if isinstance(found, list) else []

    def enable_jellyfin_library(self, library: str) -> None:
        self.call("PUT", f"/settings/jellyfin/library/{library}", body={"enabled": True})

    def initialize(self) -> None:
        self.call("POST", "/settings/initialize")

    def servers(self, manager: str) -> list[dict[str, Any]]:
        found = self.call("GET", f"/settings/{manager}")
        return found if isinstance(found, list) else []

    def add_server(self, manager: str, config: dict[str, Any]) -> None:
        self.call("POST", f"/settings/{manager}", body=config)

    def update_server(self, manager: str, server_id: int, config: dict[str, Any]) -> None:
        self.call("PUT", f"/settings/{manager}/{server_id}", body=config)

    def delete_server(self, manager: str, server_id: int) -> None:
        self.call("DELETE", f"/settings/{manager}/{server_id}")

    def request_counts(self) -> dict[str, Any]:
        found = self.call("GET", "/request/count")
        return found if isinstance(found, dict) else {}
