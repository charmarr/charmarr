# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from typing import Any, Literal

from pydantic import BaseModel, SecretStr

from arrna import CredentialFact, Fact, Settings
from arrna.ports import Http, PortError


class Arr(BaseModel, frozen=True):
    """What differs between the *arr apps."""

    name: str
    """Also the user the app runs as, and the category in download clients."""
    container: str
    port: int
    command: str
    api_version: str = "v3"


class ArrApiKey(CredentialFact):
    api_key: SecretStr


class ArrSettings(Settings):
    timezone: str = "Etc/UTC"
    log_level: Literal["trace", "debug", "info", "warn", "error"] = "info"


class ArrApi(Fact):
    """The app answers on its API with our key."""

    url: str
    """Where the app serves, with its URL base, as seen from inside the pod."""
    version: str
    key: SecretStr

    def call(self, http: Http, method: str, path: str, body: Any = None) -> Any:
        """Return the answer's JSON. Raise PortError for an error status."""
        response = http.request(
            method,
            f"{self.url}/api/{self.version}{path}",
            headers={"X-Api-Key": self.key.get_secret_value()},
            json=body,
        )
        if response.status >= 400:
            raise PortError(f"{method} {path} answered {response.status}")
        return response.data() if response.body else None
