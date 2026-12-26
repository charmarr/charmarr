# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The outside world of the charm, as far as FlareSolverr's tests need it."""

from collections.abc import Callable
from urllib.parse import urlsplit

import httpx

type Route = Callable[[httpx.Request], httpx.Response]


class FakeFlareSolverr:
    """Answers its health check while it is up, and nothing else."""

    def __init__(self) -> None:
        self.up = True
        self.calls: list[tuple[str, str]] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, urlsplit(str(request.url)).path))
        if not self.up:
            raise httpx.ConnectError("Connection refused", request=request)
        if request.url.path == "/health":
            return httpx.Response(200, json={"msg": "FlareSolverr is ready!", "status": "ok"})
        return httpx.Response(404)


class Network:
    """Routes every httpx request by host. Anything else has no answer."""

    def __init__(self, routes: dict[str, Route]) -> None:
        self._routes = routes
        self.unknown: list[str] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        host = urlsplit(str(request.url)).netloc
        route = self._routes.get(host)
        if route is None:
            self.unknown.append(host)
            raise httpx.ConnectError(f"No route to {host}", request=request)
        response = route(request)
        response.request = request
        return response
