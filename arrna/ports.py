# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Protocols for the outside world.

Every method makes one attempt with a short timeout and raises PortError if the
other side cannot be reached or refuses.
"""

import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Protocol

from pydantic import BaseModel


class PortError(Exception):
    """The outside world did not cooperate. The message must not contain secrets."""

    def __init__(self, reason: str, *, needs_human: bool = False) -> None:
        super().__init__(reason)
        self.needs_human = needs_human


class Port(Protocol):
    """Marker. Functions ask for a port by the type of their argument."""


class HttpResponse(BaseModel, frozen=True):
    status: int
    body: str = ""

    def data(self) -> Any:
        """Return the body, parsed as JSON."""
        return json.loads(self.body)


class ExecResult(BaseModel, frozen=True):
    code: int
    stdout: str = ""
    stderr: str = ""


class Http(Port, Protocol):
    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        json: Any = None,
        timeout: float | None = None,
    ) -> HttpResponse:
        """Return any response, whatever its status. Raise only without a response."""
        ...


class Files(Port, Protocol):
    """Files in a workload container."""

    def read(self, container: str, path: str) -> str | None: ...
    def write(
        self, container: str, path: str, content: str, *, uid: int, gid: int, mode: int
    ) -> None: ...
    def remove(self, container: str, path: str) -> None: ...
    def owner(self, container: str, path: str) -> tuple[int, int] | None: ...
    def set_owner(self, container: str, path: str, *, uid: int, gid: int) -> None:
        """Recursive."""
        ...

    def make_dir(self, container: str, path: str, *, uid: int, gid: int) -> None: ...


class Exec(Port, Protocol):
    def run(
        self,
        container: str,
        command: Sequence[str],
        *,
        uid: int | None = None,
        gid: int | None = None,
        timeout: float | None = None,
    ) -> ExecResult: ...


class Services(Port, Protocol):
    """The process manager of a workload container."""

    @property
    def wake_command(self) -> tuple[str, ...]:
        """A command that runs the loop again, from inside a workload container."""
        ...

    def plan(self, container: str) -> Mapping[str, Any]:
        """Return the effective plan, with `services` and `checks`."""
        ...

    def update(self, container: str, label: str, layer: Mapping[str, Any]) -> None:
        """Add the layer, then start or restart whatever it changed."""
        ...

    def running(self, container: str, service: str) -> bool: ...
    def start(self, container: str, service: str) -> None: ...


class Kube(Port, Protocol):
    """Kubernetes objects as plain dictionaries."""

    def get(
        self, api_version: str, kind: str, name: str, namespace: str | None
    ) -> dict[str, Any] | None: ...
    def find(
        self, api_version: str, kind: str, namespace: str | None, labels: Mapping[str, str]
    ) -> list[dict[str, Any]]:
        """Every object of the kind with all these labels."""
        ...

    def apply(self, manifest: Mapping[str, Any]) -> dict[str, Any]:
        """Server-side apply. Return the resulting object."""
        ...

    def patch(
        self,
        api_version: str,
        kind: str,
        name: str,
        namespace: str | None,
        patch: Mapping[str, Any],
    ) -> None:
        """Strategic merge patch."""
        ...

    def delete(self, api_version: str, kind: str, name: str, namespace: str | None) -> None: ...


class Process(Port, Protocol):
    """Background processes and small files next to the charm code."""

    @property
    def wake_command(self) -> tuple[str, ...]:
        """A command that runs the loop again, from a background process."""
        ...

    def write(self, name: str, content: str) -> bool:
        """Return True if the content changed."""
        ...

    def path(self, name: str) -> str: ...
    def ensure(self, name: str, command: Sequence[str]) -> bool:
        """Start the process unless the same command already runs. True if started."""
        ...


class Relations(Port, Protocol):
    def publish(self, endpoint: str, data: Mapping[str, Any]) -> bool:
        """Write to every relation of the endpoint. True if anything changed."""
        ...

    def clear(self, endpoint: str) -> bool: ...
    def share_secret(self, endpoint: str, label: str) -> str:
        """Grant a secret we own to the endpoint's relations and return its ID."""
        ...


class Secrets(Port, Protocol):
    """Secrets this charm owns, by label."""

    def read(self, label: str) -> Mapping[str, str] | None: ...
    def write(self, label: str, content: Mapping[str, str]) -> None: ...


class Unit(Port, Protocol):
    def ports(self) -> frozenset[int]: ...
    def set_ports(self, ports: frozenset[int]) -> None: ...


class Memory(Port, Protocol):
    """Remembers what `Once` did. Must live and die with the app's config volume."""

    def get(self, name: str) -> str | None: ...
    def set(self, name: str, value: str) -> None: ...
    def forget(self, name: str) -> None: ...


class Clock(Port, Protocol):
    def now(self) -> datetime: ...
