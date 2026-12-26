# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import logging
from typing import Any
from urllib.parse import urlencode

from arrna.ports import Http, HttpResponse, PortError
from genes.jellyfin.facts import URL

logger = logging.getLogger(__name__)

# Creating a library starts scanning it, and that outlasts a hook's usual timeout.
SLOW = 30

_CLIENT = 'MediaBrowser Client="charmarr", Device="juju", DeviceId="charmarr-jellyfin-k8s", Version="1.0.0"'


class Jellyfin:
    """Calls to Jellyfin's API. Without a token, a request only names its client."""

    def __init__(self, http: Http, url: str = URL, token: str | None = None) -> None:
        self._http = http
        self._url = url.rstrip("/")
        self._token = token

    def call(
        self,
        method: str,
        path: str,
        *,
        body: Any = None,
        query: dict[str, str] | None = None,
        token: str | None = None,
        timeout: float | None = None,
    ) -> HttpResponse:
        token = token or self._token
        authorization = f'MediaBrowser Token="{token}"' if token else _CLIENT
        url = f"{self._url}{path}" + (f"?{urlencode(query)}" if query else "")
        response = self._http.request(
            method, url, headers={"Authorization": authorization}, json=body, timeout=timeout
        )
        if response.status >= 400:
            raise PortError(f"{method} {path} answered {response.status}")
        return response

    def wizard_completed(self) -> bool:
        return bool(self.call("GET", "/System/Info/Public").data().get("StartupWizardCompleted"))

    def complete_wizard(self, username: str, password: str) -> None:
        """Anonymous, and refused once the wizard is complete."""
        self.call(
            "POST",
            "/Startup/Configuration",
            body={
                "UICulture": "en-US",
                "MetadataCountryCode": "US",
                "PreferredMetadataLanguage": "en",
            },
            timeout=SLOW,
        )
        # POST /Startup/User answers 404 until the default user was read once. On 10.11.11.
        self.call("GET", "/Startup/User")
        self.call("POST", "/Startup/User", body={"Name": username, "Password": password})
        self.call(
            "POST",
            "/Startup/RemoteAccess",
            body={"EnableRemoteAccess": True, "EnableAutomaticPortMapping": False},
        )
        self.call("POST", "/Startup/Complete", timeout=SLOW)
        logger.info("Completed the Jellyfin startup wizard")

    def log_in(self, username: str, password: str) -> str:
        try:
            response = self.call(
                "POST", "/Users/AuthenticateByName", body={"Username": username, "Pw": password}
            )
        except PortError as e:
            raise PortError(f"Jellyfin refused the admin login: {e}", needs_human=True) from e
        token = response.data().get("AccessToken")
        if not token:
            raise PortError("Jellyfin gave no access token")
        return str(token)

    def keys(self, app: str, token: str | None = None) -> list[str]:
        items = self.call("GET", "/Auth/Keys", token=token).data().get("Items", [])
        return [str(item["AccessToken"]) for item in items if item.get("AppName") == app]

    def ensure_key(self, app: str, token: str) -> str:
        """Creating a key answers 204 with no body, so the key is read back from the list."""
        if existing := self.keys(app, token):
            return existing[0]
        self.call("POST", "/Auth/Keys", query={"app": app}, token=token)
        if not (made := self.keys(app, token)):
            raise PortError(f"API key {app} is missing after it was created")
        return made[0]

    def replace_key(self, app: str, current: str) -> str:
        """The new key exists before the old one goes, so a failure leaves the old one working."""
        self.call("POST", "/Auth/Keys", query={"app": app}, token=current)
        new = next((key for key in self.keys(app, current) if key != current), None)
        if new is None:
            raise PortError(f"API key {app} is missing after it was replaced")
        self.call("DELETE", f"/Auth/Keys/{current}", token=new)
        logger.info("Replaced the Jellyfin API key")
        return new

    def locations(self) -> set[str]:
        folders = self.call("GET", "/Library/VirtualFolders").data()
        return {path for folder in folders for path in folder.get("Locations", [])}

    def create_library(self, name: str, collection: str, path: str) -> None:
        """Creating the same library twice makes two, so callers look at `locations` first.

        Metadata providers are off in a library made through the API unless asked for.
        """
        self.call(
            "POST",
            "/Library/VirtualFolders",
            query={"name": name, "collectionType": collection, "refreshLibrary": "true"},
            body={
                "LibraryOptions": {
                    "PathInfos": [{"Path": path}],
                    "EnableInternetProviders": True,
                    "EnableRealtimeMonitor": True,
                }
            },
            timeout=SLOW,
        )
        logger.info("Created Jellyfin library %s (%s) at %s", name, collection, path)
