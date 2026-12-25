# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import logging
from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, SecretStr

from arrna import CredentialFact, Fact, Settings, fingerprint
from arrna.ports import Http, HttpResponse, Memory, PortError

logger = logging.getLogger(__name__)

# What the app shows in place of a stored secret.
MASK = "********"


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

    def send(self, http: Http, method: str, path: str, body: Any = None) -> HttpResponse:
        """Return the answer, whatever its status."""
        return http.request(
            method,
            f"{self.url}/api/{self.version}{path}",
            headers={"X-Api-Key": self.key.get_secret_value()},
            json=body,
        )

    def call(self, http: Http, method: str, path: str, body: Any = None) -> Any:
        """Return the answer's JSON. Raise PortError for any answer but a success.

        A redirect is not an answer: the app redirects to the URL base it started with, so
        one means it has not restarted under the new base yet.
        """
        response = self.send(http, method, path, body)
        if not 200 <= response.status < 300:
            raise PortError(f"{method} {path} answered {response.status}")
        return response.data() if response.body else None

    def sync_items(
        self,
        http: Http,
        memory: Memory,
        *,
        path: str,
        kind: str,
        wanted: Mapping[str, Mapping[str, Any]],
        prune: bool,
        compared: tuple[str, ...],
    ) -> bool:
        """Make the named items at `path` match `wanted`, and return whether anything changed.

        With `prune`, items not wanted are removed. Without it, only wanted ones change.
        A wanted name is kept on one item only, the oldest.
        `compared` lists the top-level keys that tell an item has changed, next to its fields.
        """
        current: dict[str, Any] = {}
        changed = False
        for item in sorted(self.call(http, "GET", path), key=lambda item: item["id"]):
            name = item["name"]
            # A POST that timed out may still have been saved, and then added again.
            if name in current and name in wanted:
                logger.info("Removing duplicate %s %s (id %s)", kind, name, item["id"])
                self.call(http, "DELETE", f"{path}/{item['id']}")
                changed = True
            else:
                current.setdefault(name, item)
        for name, item in current.items():
            if name not in wanted and prune:
                logger.info("Removing %s %s", kind, name)
                self.call(http, "DELETE", f"{path}/{item['id']}")
                memory.forget(_written(kind, name))
                changed = True
        for name, body in wanted.items():
            item = current.get(name)
            # The app masks secrets, so only this tells whether one has changed since.
            version = fingerprint(body)
            if item is None:
                logger.info("Adding %s %s", kind, name)
                self.call(http, "POST", path, dict(body))
            elif _differs(item, body, compared) or memory.get(_written(kind, name)) != version:
                logger.info("Updating %s %s", kind, name)
                self.call(http, "PUT", f"{path}/{item['id']}", {**body, "id": item["id"]})
            else:
                continue
            memory.set(_written(kind, name), version)
            changed = True
        return changed


def _written(kind: str, name: str) -> str:
    return f"{kind}/{name}"


def _differs(
    current: Mapping[str, Any], wanted: Mapping[str, Any], compared: tuple[str, ...]
) -> bool:
    if any(current.get(key) != wanted.get(key) for key in compared):
        return True
    fields = {field["name"]: field.get("value") for field in current.get("fields", [])}
    return any(
        fields.get(field["name"]) not in (field["value"], MASK) for field in wanted["fields"]
    )
