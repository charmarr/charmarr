# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The types genes are written against. No behaviour lives here."""

from collections.abc import Callable, Mapping
from datetime import timedelta
from enum import IntEnum
from typing import Any, ClassVar, Self

from pydantic import BaseModel, ConfigDict, SecretStr


class RecipeError(Exception):
    """The recipe is wired up wrongly. Raised while building, never by an app."""


class Conflict(Exception):  # noqa: N818
    """Two genes want different things for the same key."""


class EffectFailed(Exception):  # noqa: N818
    """A handler could not make its effect true in this hook."""

    def __init__(self, reason: str, *, needs_human: bool = False) -> None:
        super().__init__(reason)
        self.reason = reason
        self.needs_human = needs_human


# --- Facts


class Fact(BaseModel):
    """Something known."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)


class Unknown(Fact):
    """Not known yet. Functions that need the fact do not run."""

    reason: str


class Blocked(Fact):
    """Cannot be known until a human acts. Also usable as a status."""

    reason: str


class Identity(Fact):
    app: str
    model: str
    unit: str
    leader: bool
    planned_units: int
    service_host: str


class Containers(Fact):
    reachable: frozenset[str]


class Endpoints(Fact):
    """Every declared relation endpoint with the names of the related apps."""

    related: Mapping[str, tuple[str, ...]]


class ConfigSecret(BaseModel, frozen=True):
    """Content of a secret the user passed in through config."""

    content: Mapping[str, SecretStr]


class Settings(Fact):
    """Subclass once per gene with the config options it reads."""


class CredentialFact(Fact):
    """A secret this charm owns.

    Every field is a SecretStr. Underscores become dashes in the stored secret,
    so `api_key` is stored as `api-key`.
    """

    model_config = ConfigDict(
        alias_generator=lambda name: name.replace("_", "-"), populate_by_name=True
    )

    def to_content(self) -> dict[str, str]:
        return {
            alias: value.get_secret_value()
            for alias, value in self.model_dump(by_alias=True).items()
        }

    @classmethod
    def from_content(cls, content: Mapping[str, str]) -> Self:
        return cls.model_validate(dict(content))


class Previous[C: CredentialFact](Fact):
    """The value a credential had before rotation, or None the first time."""

    value: C | None = None


class Peer[M: BaseModel](BaseModel, frozen=True):
    app: str
    data: M
    secrets: Mapping[str, Mapping[str, SecretStr]] = {}


class Peers[M: BaseModel](Fact):
    """Related apps. `pending` means at least one has no valid data yet."""

    ready: tuple[Peer[M], ...] = ()
    pending: bool = False


# --- Effects


class Phase(IntEnum):
    PUBLISH = 1
    KUBE = 2
    FILES = 3
    SERVICES = 4
    API = 5


class Effect(BaseModel):
    """Something that should be true."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    phase: ClassVar[Phase]

    collected: ClassVar[bool] = False
    """All effects of this type go to one handler call."""

    inert: ClassVar[bool] = False
    """A change cannot affect any observed fact, so it needs no further pass."""

    shapes_pod: ClassVar[bool] = False
    """A change restarts the pod."""

    @property
    def key(self) -> str:
        """Which thing this is about. Two effects of a type may not disagree about one key."""
        return ""

    @property
    def runs_in(self) -> str | None:
        """Container that must be reachable."""
        return None


class Absent(BaseModel, frozen=True):
    """The thing described by `effect` should not exist."""

    effect: Effect


class Once(BaseModel, frozen=True):
    """Apply `effect` when `inputs` differ from the last success, or after `max_age`.

    Only for work that is expensive to check.
    """

    name: str
    effect: Effect
    inputs: tuple[Any, ...]
    max_age: timedelta | None = None


type AnyEffect = Effect | Absent | Once


class Waiting(BaseModel, frozen=True):
    reason: str


class Active(BaseModel, frozen=True):
    message: str = ""


type Status = Waiting | Active | Blocked


class Desired(BaseModel, frozen=True):
    """What a gene wants to be true."""

    effects: tuple[AnyEffect, ...] = ()
    status: Status | None = None

    @classmethod
    def of(cls, *effects: AnyEffect, status: Status | None = None) -> Self:
        return cls(effects=effects, status=status)


# --- Genes

type Function = Callable[..., Any]
type Functions = Function | tuple[Function, ...]


class Handler(BaseModel, frozen=True):
    """How to make an effect true, and how to undo it.

    Each function returns True if it changed something. A plain effect passes the
    effect itself. A collected effect passes `present` and `absent` tuples to `apply`,
    and has no `remove`.
    """

    apply: Function
    remove: Function | None = None


class Need(BaseModel, frozen=True):
    """A relation endpoint this gene reads."""

    endpoint: str
    model: type[BaseModel]
    secrets: tuple[str, ...] = ()
    """Fields of `model` that hold a secret ID. The content ends up in `Peer.secrets`."""
    required: bool = False
    """Block while nothing is related. The `Peers` fact is `Blocked` until then."""


class Credential(BaseModel, frozen=True):
    label: str
    fact: type[CredentialFact]
    create: Function
    """Runs when the secret does not exist or is rotated. May write to the app."""
    rotation: str | None = None
    """Config option with the rotation policy: disabled, daily, monthly or yearly."""


class Action(BaseModel, frozen=True):
    """A Juju action that replaces a credential or repeats a `Once`, then runs the loop."""

    name: str
    rotates: str | None = None
    reruns: str | None = None


class Offer(BaseModel, frozen=True):
    """A third-party charm library. It must exist before any event runs, so it is no effect."""

    endpoint: str
    create: Function
    """Gets the charm and returns the library object."""
    read: Function | None = None
    """Gets the library object and returns a fact, for example the ingress URL."""
    options: tuple[str, ...] = ()
    """Config options `create` reads."""


class Gene(BaseModel, frozen=True):
    name: str
    needs: tuple[Need, ...] = ()
    credentials: tuple[Credential, ...] = ()
    derive: Functions = ()
    observe: Functions = ()
    decide: Functions = ()
    teardown: Functions = ()
    handlers: Mapping[type[Effect], Function | Handler] = {}
    actions: tuple[Action, ...] = ()
    offers: tuple[Offer, ...] = ()
    endpoints: tuple[str, ...] = ()
    """Endpoints used beyond those in `needs` and `offers`, usually to publish."""
    containers: tuple[str, ...] = ()
    storages: tuple[str, ...] = ()
    every_unit: bool = False


# --- Result


class Failure(BaseModel, frozen=True):
    gene: str
    effect: str
    reason: str
    needs_human: bool = False


class Report(BaseModel, frozen=True):
    """Everything status is built from. Contains reasons, never fact values."""

    blocked: tuple[str, ...] = ()
    waiting: tuple[str, ...] = ()
    active: tuple[str, ...] = ()
    failures: tuple[Failure, ...] = ()
    changed: bool = False
    settled: bool = True
    pod_outdated: bool = False
    passes: int = 0
