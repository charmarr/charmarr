# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Every mistake in a recipe is reported while building it."""

import pytest
from pydantic import BaseModel, SecretStr

from arrna import (
    Action,
    Blocked,
    Credential,
    CredentialFact,
    Desired,
    Effect,
    Fact,
    Gene,
    Handler,
    Need,
    Peers,
    Phase,
    Previous,
    RecipeError,
    Settings,
    build,
)
from arrna.effects import Metrics, Publish
from arrna.ports import Http
from example_genes import APP, CLIENT


class A(Fact): ...


class B(Fact): ...


class Data(BaseModel):
    x: int


class Token(CredentialFact):
    token: SecretStr


class Plain(CredentialFact):
    token: str


class Touch(Effect):
    phase = Phase.API


def make_a() -> A:
    return A()


def a_from_b(b: B) -> A:
    return A()


def b_from_a(a: A) -> B:
    return B()


def needs_a(a: A) -> Desired:
    return Desired()


def impure(a: A, http: Http) -> Desired:
    return Desired()


def no_hint(a) -> Desired:  # type: ignore[no-untyped-def]
    return Desired()


def variadic(*a: A) -> Desired:
    return Desired()


def two_facts(x: A | B) -> Desired:
    return Desired()


def not_a_fact(x: int) -> Desired:
    return Desired()


def returns_fact(a: A) -> A:
    return a


def returns_two() -> A | B:
    return A()


def returns_settings() -> Settings:
    return Settings()


def needs_previous(p: Previous[Token]) -> Desired:
    return Desired()


def make_token(p: Previous[Token]) -> Token:
    return Token(token=SecretStr(""))


def make_plain() -> Plain:
    return Plain(token="")


def touch(effect: Touch) -> bool:
    return False


def touch_with_fact(effect: Touch, a: A) -> bool:
    return False


GIVES_A = Gene(name="a", derive=make_a)
WANTS_A = Gene(name="w", decide=needs_a)


@pytest.mark.parametrize(
    ("genes", "message"),
    [
        ([WANTS_A], "needs A, which nothing provides"),
        ([GIVES_A, Gene(name="a2", observe=make_a)], "A is provided by both a.make_a and a2"),
        (
            [Gene(name="x", derive=(a_from_b, b_from_a))],
            "in a circle: A -> B -> A",
        ),
        (
            [Gene(name="x", handlers={Touch: touch}), Gene(name="y", handlers={Touch: touch})],
            "Touch is handled by both x and y",
        ),
        ([Gene(name="x", handlers={Publish: touch})], "Publish is handled by both arrna and x"),
        (
            [
                Gene(name="x", needs=(Need(endpoint="one", model=Data),)),
                Gene(name="y", needs=(Need(endpoint="two", model=Data),)),
            ],
            "Data is needed by both x and y",
        ),
        ([Gene(name="x"), Gene(name="x")], "Gene name 'x' is used 2 times"),
        ([Gene(name="x", needs=(Need(endpoint="e", model=Data, secrets=("y",)),))], "no field"),
        ([GIVES_A, Gene(name="x", decide=impure)], "must be pure, but asks for the port Http"),
        ([GIVES_A, Gene(name="x", decide=no_hint)], "no type hint for 'a'"),
        ([GIVES_A, Gene(name="x", decide=variadic)], r"may not use \*args"),
        ([GIVES_A, Gene(name="x", decide=two_facts)], "exactly one fact type in 'x'"),
        ([Gene(name="x", decide=not_a_fact)], "asks for int, which is not a fact"),
        ([GIVES_A, Gene(name="x", decide=returns_fact)], "to return Desired or Blocked"),
        ([Gene(name="x", derive=returns_two)], "return exactly one fact type"),
        ([Gene(name="x", derive=returns_settings)], "a base fact"),
        ([Gene(name="x", decide=needs_previous)], "may only ask for Previous of the credential"),
        ([Gene(name="x", handlers={Touch: touch_with_fact})], "gets its data from the effect"),
        (
            [Gene(name="x", handlers={Metrics: Handler(apply=touch, remove=touch)})],
            "handled by both",
        ),
        (
            [Gene(name="x", credentials=(Credential(label="p", fact=Plain, create=make_plain),))],
            "Plain.token must be a SecretStr",
        ),
        (
            [Gene(name="x", credentials=(Credential(label="t", fact=Token, create=make_plain),))],
            "must return Token",
        ),
        ([Gene(name="x", actions=(Action(name="r", rotates="nope"),))], "which is no credential"),
    ],
)
def test_mistake_is_explained(genes: list[Gene], message: str) -> None:
    with pytest.raises(RecipeError, match=message):
        build(genes)


def test_recipe_lists_what_it_needs_from_outside() -> None:
    recipe = build([APP, CLIENT])

    assert [need.endpoint for need in recipe.needs] == ["server"]
    assert [credential.label for credential in recipe.credentials] == ["api-key"]
    assert [settings.__name__ for settings in recipe.settings] == ["AppSettings"]


def test_optional_inputs_and_blocked_results_are_allowed() -> None:
    def decide(peers: Peers[Data], a: A | Blocked) -> Desired | Blocked:
        return Desired()

    build([GIVES_A, Gene(name="x", needs=(Need(endpoint="e", model=Data),), decide=decide)])
