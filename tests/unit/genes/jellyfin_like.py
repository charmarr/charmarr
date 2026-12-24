# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""A Jellyfin-like recipe on in-memory fakes, and a fake Jellyfin API."""

import json
import re
import secrets
from collections.abc import Mapping
from typing import Any
from urllib.parse import parse_qs, urlsplit

from arrna import Fact, Gene, Peers, Report
from arrna._peers import gather_peers
from arrna.ports import HttpResponse, PortError
from arrna.testing import App
from genes import arr_app, jellyfin, media_server
from genes.jellyfin.facts import SYSTEM_XML

SEEDED = "<ServerConfiguration>\n  <EnableMetrics>false</EnableMetrics>\n</ServerConfiguration>\n"


def recipe() -> list[Gene]:
    return [
        arr_app.run_as(uid=1000, gid=1000),
        media_server.LIBRARIES,
        jellyfin.GENE,
        jellyfin.READINESS,
    ]


class FakeJellyfin:
    """Answers while the service runs, and rejects what the real one rejects."""

    def __init__(self, app: App) -> None:
        self._app = app
        self.completed = False
        self.user: tuple[str, str] | None = None
        self.default_user_read = False
        self.keys: dict[str, str] = {}
        self.sessions: set[str] = set()
        self.libraries: list[tuple[str, str, str]] = []
        self.fail_on: str | None = None
        self.tokens: list[str | None] = []
        self.down = False
        app.fakes.http.request = self.request  # type: ignore[method-assign]

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        json: Any = None,
        timeout: float | None = None,
    ) -> HttpResponse:
        token = re.search(r'Token="([^"]+)"', (headers or {}).get("Authorization", ""))
        self.tokens.append(token[1] if token else None)
        fakes = self._app.fakes
        fakes.http.calls.append((method, url))
        fakes.http.writes += method != "GET"
        if self.down or not fakes.services.running("jellyfin", "jellyfin"):
            raise PortError("Connection refused")
        if fakes.files.read("jellyfin", SYSTEM_XML) is None:
            fakes.files.write("jellyfin", SYSTEM_XML, SEEDED, uid=1000, gid=1000, mode=0o644)
        parts = urlsplit(url)
        if self.fail_on == parts.path:
            return HttpResponse(status=500)
        query = {name: values[0] for name, values in parse_qs(parts.query).items()}
        return self._answer(method, parts.path, query, json, token[1] if token else None)

    def _answer(
        self, method: str, path: str, query: dict[str, str], body: Any, token: str | None
    ) -> HttpResponse:
        match method, path:
            case "GET", "/System/Info/Public":
                return _ok({"StartupWizardCompleted": self.completed})
            case _, _ if path.startswith("/Startup/"):
                return self._startup(method, path, body)
            case "POST", "/Users/AuthenticateByName":
                if self.user != (body["Username"], body["Pw"]):
                    return HttpResponse(status=401)
                self.sessions.add(session := secrets.token_hex(8))
                return _ok({"AccessToken": session})
        if token not in self.sessions and token not in self.keys:
            return HttpResponse(status=401)
        match method, path:
            case "GET", "/Auth/Keys":
                return _ok(
                    {"Items": [{"AppName": a, "AccessToken": t} for t, a in self.keys.items()]}
                )
            case "POST", "/Auth/Keys":
                self.keys[secrets.token_hex(8)] = query["app"]
                return HttpResponse(status=204)
            case "DELETE", _ if path.startswith("/Auth/Keys/"):
                self.keys.pop(path.removeprefix("/Auth/Keys/"), None)
                return HttpResponse(status=204)
            case "GET", "/Library/VirtualFolders":
                return _ok(
                    [
                        {"Name": n, "CollectionType": t, "Locations": [p]}
                        for n, t, p in self.libraries
                    ]
                )
            case "POST", "/Library/VirtualFolders":
                (info,) = body["LibraryOptions"]["PathInfos"]
                self.libraries.append((query["name"], query["collectionType"], info["Path"]))
                return HttpResponse(status=204)
        return HttpResponse(status=404)

    def _startup(self, method: str, path: str, body: Any) -> HttpResponse:
        if self.completed:
            return HttpResponse(status=401)
        match method, path:
            case "GET", "/Startup/User":
                self.default_user_read = True
                return _ok({})
            case "POST", "/Startup/User":
                if not self.default_user_read:
                    return HttpResponse(status=404)
                self.user = (body["Name"], body["Password"])
            case "POST", "/Startup/Complete":
                self.completed = True
        return HttpResponse(status=204)


def _ok(body: Any) -> HttpResponse:
    return HttpResponse(status=200, body=json.dumps(body))


class Jellyfin:
    """The recipe, its fakes, and what is related to it."""

    def __init__(self) -> None:
        self.app = App("jellyfin", recipe(), containers=("jellyfin",), model="media")
        self.app.fakes.files.make_dir("jellyfin", "/config", uid=0, gid=0)
        self.api = FakeJellyfin(self.app)
        self.facts: dict[type[Fact], Fact] = {}
        self._published: dict[str, dict[str, str]] = {}

    def relate(self, endpoint: str, app: str, data: Mapping[str, Any]) -> None:
        self._published.setdefault(endpoint, {})[app] = json.dumps(data)

    def run(self, **options: Any) -> Report:
        base = self.app.base(
            {endpoint: tuple(sorted(apps)) for endpoint, apps in self._published.items()}
        )
        for need in self.app.recipe.needs:
            published = self._published.get(need.endpoint, {})
            base[Peers[need.model]] = gather_peers(need, published.items(), lambda _: None)
        base.update(self.facts)
        return self.app.run(base, **options)

    def settle(self) -> Report:
        """Run like Juju would: again after each change, until nothing changes."""
        for _ in range(8):
            report = self.run()
            if not report.changed:
                return report
        raise AssertionError("Still changing")

    @property
    def fakes(self) -> Any:
        return self.app.fakes
