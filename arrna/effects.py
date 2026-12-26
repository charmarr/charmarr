# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Effects any charm can use. Genes add their own by subclassing Effect."""

from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, SecretStr

from arrna.contract import Effect, Phase


class ContainerEffect(Effect):
    """An effect inside a workload container."""

    container: str

    @property
    def runs_in(self) -> str | None:
        return self.container


# --- PUBLISH


class Publish(Effect):
    """Relation data for every app related to `endpoint`.

    `secrets` maps a field of `model` to the label of a credential. The ID is
    filled in and the secret is granted when the effect is applied.
    """

    phase = Phase.PUBLISH
    inert = True

    endpoint: str
    model: type[BaseModel]
    values: Mapping[str, Any] = {}
    secrets: Mapping[str, str] = {}

    @property
    def key(self) -> str:
        return self.endpoint


class OpenPorts(Effect):
    phase = Phase.PUBLISH
    collected = True
    inert = True

    ports: tuple[int, ...]

    @property
    def key(self) -> str:
        return ",".join(map(str, self.ports))


class MetricSample(BaseModel, frozen=True):
    value: float
    labels: Mapping[str, str] = {}


class Metrics(Effect):
    """One metric family."""

    phase = Phase.PUBLISH
    collected = True
    inert = True

    name: str
    help: str
    type: Literal["gauge", "counter"] = "gauge"
    samples: tuple[MetricSample, ...] = ()

    @property
    def key(self) -> str:
        return self.name


# --- KUBE


class PodPart(Effect):
    """One piece of the charm's own pod. All pieces go into a single patch.

    | kind              | target    | name            | value                   |
    | ----------------- | --------- | --------------- | ----------------------- |
    | `volume`          |           | volume name     | volume, without name    |
    | `mount`           | container | mount path      | mount, without path     |
    | `container`       |           | container name  | container, without name |
    | `init-container`  |           | container name  | container, without name |
    | `container-field` | container | field           | value of the field      |
    | `pod-field`       |           | field           | value of the field      |
    | `annotation`      |           | annotation name | text                    |
    """

    phase = Phase.KUBE
    collected = True
    shapes_pod = True

    kind: Literal[
        "volume",
        "mount",
        "container",
        "init-container",
        "container-field",
        "pod-field",
        "annotation",
    ]
    name: str
    target: str = ""
    value: Any = None

    @property
    def key(self) -> str:
        return f"{self.kind}/{self.target}/{self.name}"


class KubeObject(Effect):
    """A whole Kubernetes object. Fields missing from the manifest are left alone."""

    phase = Phase.KUBE

    manifest: Mapping[str, Any]

    @property
    def key(self) -> str:
        meta = self.manifest["metadata"]
        return f"{self.manifest['kind']}/{meta.get('namespace', '')}/{meta['name']}"


# --- FILES


class EnsureOwner(ContainerEffect):
    """`path` and everything below it belongs to uid and gid. Checks `path` only."""

    phase = Phase.FILES

    path: str
    uid: int
    gid: int

    @property
    def key(self) -> str:
        return f"{self.container}:{self.path}"


class EnsureDir(ContainerEffect):
    phase = Phase.FILES

    path: str
    uid: int
    gid: int

    @property
    def key(self) -> str:
        return f"{self.container}:{self.path}"


class EnsureUser(ContainerEffect):
    phase = Phase.FILES

    name: str
    uid: int
    gid: int
    home: str = "/"

    @property
    def key(self) -> str:
        return f"{self.container}:{self.uid}"


class WriteFile(ContainerEffect):
    """The file has exactly this content. To edit a file the app also writes, use your own effect."""

    phase = Phase.FILES

    path: str
    content: str | SecretStr
    uid: int
    gid: int
    mode: int = 0o644

    @property
    def key(self) -> str:
        return f"{self.container}:{self.path}"


# --- SERVICES


class RunService(ContainerEffect):
    """The service runs with this definition.

    `restart_on` restarts it when any value changes, for settings the app reads
    from a file only at start.
    """

    phase = Phase.SERVICES

    name: str
    command: str
    environment: Mapping[str, str | SecretStr] = {}
    uid: int | None = None
    gid: int | None = None
    working_dir: str | None = None
    restart_on: tuple[Any, ...] = ()

    @property
    def key(self) -> str:
        return f"{self.container}:{self.name}"


class ReadyCheck(ContainerEffect):
    """Kubernetes sends traffic only while this URL answers."""

    phase = Phase.SERVICES
    inert = True

    name: str
    url: str
    period: int = 10
    timeout: int = 3
    threshold: int = 3

    @property
    def key(self) -> str:
        return f"{self.container}:{self.name}"


class HttpProbe(BaseModel, frozen=True):
    """Whether a local URL answers without an error. Needs curl or wget."""

    port: int
    path: str = "/"


class CommandProbe(BaseModel, frozen=True):
    """Whether a command succeeds. Give the command its own short timeout."""

    command: tuple[str, ...]


class Watch(Effect):
    """Wake the charm whenever the answer to `probe` changes.

    Tests every second, starting with the first answer. An `HttpProbe` also notices
    an app that restarted between two tests. Without a `container` the probe runs
    next to the charm. Give it the app's `restart_on` if the charm has to look again
    after a restart that a `CommandProbe` cannot see.
    """

    phase = Phase.SERVICES
    inert = True

    name: str
    probe: HttpProbe | CommandProbe
    container: str = ""
    restart_on: tuple[Any, ...] = ()

    @property
    def runs_in(self) -> str | None:
        return self.container or None

    @property
    def key(self) -> str:
        return f"{self.container}:{self.name}"
