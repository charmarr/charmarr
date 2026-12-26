# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from collections.abc import Callable
from typing import Any

import pytest

from arrna.ports import HttpResponse, PortError
from arrna.testing import App
from example_genes import APP


def serve(app: App) -> Callable[[str, str, Any], HttpResponse]:
    """Answer like the made-up app: only while its service runs, and it stores a greeting."""
    state = {"greeting": ""}

    def answer(method: str, url: str, body: Any) -> HttpResponse:
        if not app.fakes.services.running("app", "app"):
            raise PortError("Connection refused")
        if method == "POST":
            state["greeting"] = body
        return HttpResponse(
            status=200, body="v1" if url.endswith("version") else state["greeting"]
        )

    return answer


@pytest.fixture
def app() -> App:
    app = App("counter", [APP], containers=["app"])
    app.fakes.http.answer = serve(app)
    return app
