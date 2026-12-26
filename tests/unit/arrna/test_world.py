# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from typing import Any

import pytest

from arrna.ports import HttpResponse
from arrna.testing import App, World
from example_genes import CLIENT


@pytest.fixture
def world(app: App) -> World:
    client = App("client", [CLIENT])
    state = {"file": ""}

    def answer(method: str, url: str, body: Any) -> HttpResponse:
        if method == "PUT":
            state["file"] = body
        return HttpResponse(status=200, body=state["file"])

    client.fakes.http.answer = answer
    world = World(client, app)
    world.relate("client:server", "counter:server")
    return world


def client_file(world: World) -> str:
    http = world.apps["client"].fakes.http
    return http.request("GET", "http://client").body


def test_two_related_apps_settle_and_then_write_nothing(world: World) -> None:
    world.settle()
    assert client_file(world) == "('counter=key-1',)"

    writes = world.writes
    world.settle()
    assert world.writes == writes


def test_rotation_reaches_the_other_app(world: World) -> None:
    world.settle()
    app = world.apps["counter"]
    app.run(rotate=["api-key"])

    world.settle()

    assert client_file(world) == "('counter=key-2',)"


def test_unrelated_app_disappears(world: World) -> None:
    world.settle()
    world.unrelate("client:server", "counter:server")

    world.settle()

    assert client_file(world) == "()"
