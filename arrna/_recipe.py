# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Turns a tuple of genes into something the engine can run, or explains why not."""

import inspect
from collections import Counter
from collections.abc import Iterable, Mapping, Set
from enum import Enum
from types import UnionType
from typing import Any, TypeAliasType, Union, get_args, get_origin, get_type_hints

from pydantic import BaseModel, SecretStr

from arrna.contract import (
    Blocked,
    Containers,
    Credential,
    CredentialFact,
    Desired,
    Effect,
    Endpoints,
    Fact,
    Function,
    Functions,
    Gene,
    Handler,
    Identity,
    Need,
    Offer,
    Peers,
    Previous,
    RecipeError,
    Settings,
    Unknown,
)
from arrna.ports import Port

BASE_FACTS: frozenset[type[Fact]] = frozenset({Identity, Containers, Endpoints})


class Param(BaseModel, frozen=True):
    name: str
    type: type
    is_port: bool = False
    takes_unknown: bool = False
    takes_blocked: bool = False


class Call(BaseModel, frozen=True):
    """A function together with what its signature asks for."""

    gene: str
    function: Function
    params: tuple[Param, ...]

    @property
    def label(self) -> str:
        return f"{self.gene}.{getattr(self.function, '__name__', 'function')}"

    @property
    def facts(self) -> tuple[Param, ...]:
        return tuple(p for p in self.params if not p.is_port)


class Provider(BaseModel, frozen=True):
    call: Call
    credential: Credential | None = None


class BoundHandler(BaseModel, frozen=True):
    apply: Call
    remove: Call | None = None


class BuiltGene(BaseModel, frozen=True):
    name: str
    every_unit: bool
    decide: tuple[Call, ...]
    teardown: tuple[Call, ...]


class Recipe(BaseModel, frozen=True):
    genes: tuple[BuiltGene, ...]
    source: tuple[Gene, ...]
    providers: Mapping[type[Fact], Provider]
    handlers: Mapping[type[Effect], BoundHandler]
    settings: frozenset[type[Settings]]
    offers: Mapping[type[Fact], Offer]
    """Facts read from third-party libraries."""

    @property
    def needs(self) -> tuple[Need, ...]:
        return tuple(need for gene in self.source for need in gene.needs)

    @property
    def credentials(self) -> tuple[Credential, ...]:
        return tuple(c for gene in self.source for c in gene.credentials)


class _Allow(Enum):
    FACTS = "facts"
    FACTS_AND_PORTS = "facts and ports"


def build_recipe(
    genes: Iterable[Gene], common: Mapping[type[Effect], Function | Handler]
) -> Recipe:
    genes = tuple(genes)
    _reject_duplicates("Gene name", (g.name for g in genes))
    _reject_duplicates("Credential", (c.label for g in genes for c in g.credentials))

    peers = _peer_facts(genes)
    providers = _providers(genes)
    offers = _offers(genes, providers)
    built = tuple(
        BuiltGene(
            name=gene.name,
            every_unit=gene.every_unit,
            decide=_pure_calls(gene, gene.decide),
            teardown=_pure_calls(gene, gene.teardown),
        )
        for gene in genes
    )

    calls = [c for g in built for c in (*g.decide, *g.teardown)]
    calls += [p.call for p in providers.values()]
    settings = _check_inputs(calls, providers, peers | offers.keys())
    _check_circles(providers)
    _check_actions(genes)
    return Recipe(
        genes=built,
        source=genes,
        providers=providers,
        handlers=_handlers(genes, common),
        settings=settings,
        offers=offers,
    )


def _reject_duplicates(what: str, names: Iterable[str]) -> None:
    for name, count in Counter(names).items():
        if count > 1:
            raise RecipeError(f"{what} '{name}' is used {count} times")


def _as_tuple(functions: Functions) -> tuple[Function, ...]:
    return functions if isinstance(functions, tuple) else (functions,)


def _pure_calls(gene: Gene, functions: Functions) -> tuple[Call, ...]:
    calls = tuple(_call(gene.name, f, _Allow.FACTS) for f in _as_tuple(functions))
    for call in calls:
        returns = _members(_hints(call.function, call.label).get("return"))
        if not returns or not returns <= {Desired, Blocked}:
            raise RecipeError(f"{call.label} must be declared to return Desired or Blocked")
    return calls


def _peer_facts(genes: tuple[Gene, ...]) -> frozenset[type[Fact]]:
    seen: dict[type[BaseModel], str] = {}
    for gene in genes:
        for need in gene.needs:
            if need.model in seen:
                raise RecipeError(
                    f"{need.model.__name__} is needed by both {seen[need.model]} and {gene.name}. "
                    "Each need must use its own data model"
                )
            seen[need.model] = gene.name
            for field in need.secrets:
                if field not in need.model.model_fields:
                    raise RecipeError(f"{need.model.__name__} has no field '{field}'")
    return frozenset(Peers[model] for model in seen)


def _providers(genes: tuple[Gene, ...]) -> dict[type[Fact], Provider]:
    found: dict[type[Fact], Provider] = {}

    def add(fact: type[Fact], provider: Provider) -> None:
        if fact in found:
            raise RecipeError(
                f"{fact.__name__} is provided by both {found[fact].call.label} "
                f"and {provider.call.label}"
            )
        if fact in BASE_FACTS or issubclass(fact, Settings | Peers):
            raise RecipeError(f"{provider.call.label} provides {fact.__name__}, a base fact")
        found[fact] = provider

    for gene in genes:
        for functions, allow in (
            (gene.derive, _Allow.FACTS),
            (gene.observe, _Allow.FACTS_AND_PORTS),
        ):
            for function in _as_tuple(functions):
                call = _call(gene.name, function, allow)
                add(_provided_fact(call), Provider(call=call))
        for credential in gene.credentials:
            _check_credential(credential)
            call = _call(
                gene.name, credential.create, _Allow.FACTS_AND_PORTS, previous=credential.fact
            )
            if _provided_fact(call) is not credential.fact:
                raise RecipeError(f"{call.label} must return {credential.fact.__name__}")
            add(credential.fact, Provider(call=call, credential=credential))
    return found


def _offers(
    genes: tuple[Gene, ...], providers: Mapping[type[Fact], Provider]
) -> dict[type[Fact], Offer]:
    found: dict[type[Fact], Offer] = {}
    for gene in genes:
        for offer in gene.offers:
            if offer.read is None:
                continue
            fact = _fact_returned(offer.read, f"{gene.name}.{offer.endpoint}")
            if fact in found or fact in providers:
                raise RecipeError(f"{fact.__name__} is provided twice, once by {offer.endpoint}")
            found[fact] = offer
    return found


def _check_credential(credential: Credential) -> None:
    for name, field in credential.fact.model_fields.items():
        if field.annotation is not SecretStr:
            raise RecipeError(f"{credential.fact.__name__}.{name} must be a SecretStr")


def _provided_fact(call: Call) -> type[Fact]:
    return _fact_returned(call.function, call.label)


def _fact_returned(function: Function, label: str) -> type[Fact]:
    returns = _members(_hints(function, label).get("return")) - {Unknown, Blocked}
    facts = [t for t in returns if isinstance(t, type) and issubclass(t, Fact)]
    if len(returns) != 1 or len(facts) != 1:
        raise RecipeError(f"{label} must be declared to return exactly one fact type")
    return facts[0]


def _hints(function: Function, label: str) -> dict[str, Any]:
    try:
        return get_type_hints(function)
    except (NameError, TypeError) as e:
        raise RecipeError(f"Cannot read the type hints of {label}: {e}") from e


def _members(hint: Any) -> set[Any]:
    if isinstance(hint, TypeAliasType):
        return _members(hint.__value__)
    if get_origin(hint) in (Union, UnionType):
        return {member for arg in get_args(hint) for member in _members(arg)}
    return set() if hint is None else {hint}


def _call(
    gene: str,
    function: Function,
    allow: _Allow,
    *,
    previous: type[CredentialFact] | None = None,
    skip: int = 0,
) -> Call:
    label = f"{gene}.{getattr(function, '__name__', 'function')}"
    hints = _hints(function, label)
    params = []
    signature = list(inspect.signature(function).parameters.values())
    for parameter in signature[skip:]:
        if parameter.kind in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD):
            raise RecipeError(f"{label} may not use *args or **kwargs")
        if parameter.name not in hints:
            raise RecipeError(f"{label} has no type hint for '{parameter.name}'")
        params.append(_param(label, parameter.name, hints[parameter.name], allow, previous))
    return Call(gene=gene, function=function, params=tuple(params))


def _param(
    label: str, name: str, hint: Any, allow: _Allow, previous: type[CredentialFact] | None
) -> Param:
    members = _members(hint)
    wanted = members - {Unknown, Blocked}
    if len(wanted) != 1 or not isinstance(kind := next(iter(wanted)), type):
        raise RecipeError(f"{label} must ask for exactly one fact type in '{name}'")
    if Port in kind.__mro__:
        if allow is _Allow.FACTS:
            raise RecipeError(f"{label} must be pure, but asks for the port {kind.__name__}")
        return Param(name=name, type=kind, is_port=True)
    if not issubclass(kind, Fact):
        raise RecipeError(f"{label} asks for {kind.__name__}, which is not a fact")
    if issubclass(kind, Previous) and (previous is None or kind is not Previous[previous]):
        raise RecipeError(f"{label} may only ask for Previous of the credential it creates")
    return Param(
        name=name,
        type=kind,
        takes_unknown=Unknown in members,
        takes_blocked=Blocked in members,
    )


def _check_inputs(
    calls: list[Call],
    providers: Mapping[type[Fact], Provider],
    outside: Set[type[Fact]],
) -> frozenset[type[Settings]]:
    settings: set[type[Settings]] = set()
    for call in calls:
        for param in call.facts:
            kind = param.type
            if issubclass(kind, Settings):
                settings.add(kind)
            elif not (
                kind in BASE_FACTS
                or kind in providers
                or kind in outside
                or issubclass(kind, Previous)
            ):
                raise RecipeError(f"{call.label} needs {kind.__name__}, which nothing provides")
    return frozenset(settings)


def _check_circles(providers: Mapping[type[Fact], Provider]) -> None:
    done: set[type] = set()

    def visit(fact: type, path: tuple[type, ...]) -> None:
        if fact in path:
            circle = " -> ".join(t.__name__ for t in (*path[path.index(fact) :], fact))
            raise RecipeError(f"Facts depend on each other in a circle: {circle}")
        if fact in done or fact not in providers:
            return
        for param in providers[fact].call.facts:
            visit(param.type, (*path, fact))
        done.add(fact)

    for fact in providers:
        visit(fact, ())


def _handlers(
    genes: tuple[Gene, ...], common: Mapping[type[Effect], Function | Handler]
) -> dict[type[Effect], BoundHandler]:
    owners: dict[type[Effect], str] = {}
    bound: dict[type[Effect], BoundHandler] = {}
    sources = [("arrna", common), *((gene.name, gene.handlers) for gene in genes)]
    for owner, handlers in sources:
        for effect, handler in handlers.items():
            if effect in owners:
                raise RecipeError(
                    f"{effect.__name__} is handled by both {owners[effect]} and {owner}"
                )
            owners[effect] = owner
            if not isinstance(handler, Handler):
                handler = Handler(apply=handler)
            bound[effect] = _bind(owner, effect, handler)
    return bound


def _bind(owner: str, effect: type[Effect], handler: Handler) -> BoundHandler:
    def bind(function: Function, skip: int) -> Call:
        call = _call(owner, function, _Allow.FACTS_AND_PORTS, skip=skip)
        for param in call.facts:
            if param.type is not Identity:
                raise RecipeError(
                    f"{call.label} is a handler. It gets its data from the effect, "
                    f"not from {param.type.__name__}"
                )
        return call

    if effect.collected:
        if handler.remove:
            raise RecipeError(f"{effect.__name__} is collected, its handler needs no remove")
        return BoundHandler(apply=bind(handler.apply, 2))
    return BoundHandler(
        apply=bind(handler.apply, 1),
        remove=bind(handler.remove, 1) if handler.remove else None,
    )


def _check_actions(genes: tuple[Gene, ...]) -> None:
    labels = {c.label for gene in genes for c in gene.credentials}
    _reject_duplicates("Action", (a.name for g in genes for a in g.actions))
    _reject_duplicates("Offered endpoint", (o.endpoint for g in genes for o in g.offers))
    for gene in genes:
        for action in gene.actions:
            if action.rotates and action.rotates not in labels:
                raise RecipeError(
                    f"Action {action.name} rotates '{action.rotates}', which is no credential"
                )
