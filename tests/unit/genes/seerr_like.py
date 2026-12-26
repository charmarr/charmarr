# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""A Seerr-like recipe on in-memory fakes, and a fake Seerr API."""

import json
import secrets
from collections.abc import Mapping
from typing import Any
from urllib.parse import parse_qs, urlsplit

from arrna import Fact, Gene, Peers, Report
from arrna._peers import gather_peers
from arrna.ports import HttpResponse, PortError
from arrna.testing import App
from genes import arr_app, seerr
from genes.seerr.facts import SETTINGS_JSON


def recipe() -> list[Gene]:
    return [arr_app.run_as(uid=1000, gid=1000), seerr.GENE, seerr.READINESS]


class FakeSeerr:
    """Answers while the service runs. Like the real one, it writes settings.json when it starts
    and keeps the key it read until it starts again."""

    def __init__(self, app: App) -> None:
        self._app = app
        self.key = ""
        self.seen_starts = 0
        self.initialized = False
        self.admin: str | None = None
        self.jellyfin_users: dict[tuple[str, str], bool] = {}
        self.jellyfin_libraries: list[dict[str, str]] = []
        self.enabled: list[str] = []
        self.servers: dict[str, list[dict[str, Any]]] = {"radarr": [], "sonarr": []}
        self.counts: dict[str, Any] = {"pending": 1, "note": "x"}
        self.fail_on: str | None = None
        self.down = False
        self.jellyfin_id: str | None = "0f1e2d3c4b5a69788796a5b4c3d2e1f0"
        """What the related Jellyfin answers as its Id. None while it does not answer."""
        app.fakes.http.request = self.request  # type: ignore[method-assign]

    @property
    def settings(self) -> dict[str, Any]:
        return json.loads(self._app.fakes.files.read("seerr", SETTINGS_JSON) or "{}")

    def save(self, settings: dict[str, Any]) -> None:
        self._app.fakes.files.content["seerr", SETTINGS_JSON] = json.dumps(settings)

    def _start(self) -> None:
        if self._app.fakes.files.read("seerr", SETTINGS_JSON) is None:
            self.save({"main": {"apiKey": secrets.token_urlsafe(12), "mediaServerType": 4}})
        self.key = self.settings["main"]["apiKey"]

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        json: Any = None,
        timeout: float | None = None,
    ) -> HttpResponse:
        fakes = self._app.fakes
        fakes.http.calls.append((method, url))
        fakes.http.writes += method != "GET"
        parts = urlsplit(url)
        if parts.hostname != "localhost":
            return self._jellyfin(method, parts.path)
        if self.down or not fakes.services.running("seerr", "seerr"):
            raise PortError("Connection refused")
        if len(fakes.services.restarts) != self.seen_starts:
            self.seen_starts = len(fakes.services.restarts)
            self._start()
        path = parts.path.removeprefix("/api/v1")
        if self.fail_on == path:
            return HttpResponse(status=500)
        query = {name: values[0] for name, values in parse_qs(parts.query).items()}
        return self._answer(method, path, query, json, (headers or {}).get("X-Api-Key"))

    def _answer(
        self, method: str, path: str, query: dict[str, str], body: Any, key: str | None
    ) -> HttpResponse:
        match method, path:
            case "GET", "/settings/public":
                return _ok({"initialized": self.initialized})
            case "POST", "/auth/jellyfin":
                if self.admin or not self.jellyfin_users.get((body["username"], body["password"])):
                    return HttpResponse(status=401)
                self.admin = body["username"]
                settings = self.settings
                settings["main"]["mediaServerType"] = 2
                settings["jellyfin"] = {"serverId": self.jellyfin_id}
                self.save(settings)
                return _ok({})
        if key != self.key or self.admin is None:
            return HttpResponse(status=403)
        match method, path.strip("/").split("/"):
            case "POST", ["settings", "jellyfin", "library", "sync"]:
                return _ok(self.jellyfin_libraries) if self.jellyfin_libraries else _status(404)
            case "PUT", ["settings", "jellyfin", "library", library] if body == {"enabled": True}:
                self.enabled.append(library)
                return _ok({})
            case "POST", ["settings", "initialize"]:
                self.initialized = True
                return _ok({})
            case "GET", ["request", "count"]:
                return _ok(self.counts)
            case _, ["settings", ("radarr" | "sonarr") as kind, *rest]:
                return self._servers(method, self.servers[kind], rest, body)
        return _status(404)

    def _jellyfin(self, method: str, path: str) -> HttpResponse:
        if self.jellyfin_id is None:
            raise PortError("Connection refused")
        if (method, path) == ("GET", "/System/Info/Public"):
            return _ok({"Id": self.jellyfin_id})
        return _status(404)

    def _servers(
        self, method: str, servers: list[dict[str, Any]], rest: list[str], body: Any
    ) -> HttpResponse:
        if method == "GET":
            return _ok(servers)
        if method == "POST":
            servers.append({**body, "id": len(servers) + 100})
            return _ok({})
        found = next(s for s in servers if s["id"] == int(rest[0]))
        if method == "PUT":
            found.update(body)
        else:
            servers.remove(found)
        return _ok({})


def _ok(body: Any) -> HttpResponse:
    return HttpResponse(status=200, body=json.dumps(body))


def _status(code: int) -> HttpResponse:
    return HttpResponse(status=code)


class Seerr:
    """The recipe, its fakes, and what is related to it."""

    def __init__(self) -> None:
        self.app = App("seerr", recipe(), containers=("seerr",), model="media")
        self.app.fakes.files.make_dir("seerr", "/app/config", uid=0, gid=0)
        self.api = FakeSeerr(self.app)
        self.facts: dict[type[Fact], Fact] = {}
        self._published: dict[str, dict[str, str]] = {}
        self.shared: dict[str, dict[str, str]] = {}

    def relate(
        self,
        endpoint: str,
        app: str,
        data: Mapping[str, Any],
        secret: dict[str, str] | None = None,
    ) -> None:
        if secret is not None:
            field = "credentials_secret_id" if endpoint == "media-server" else "api_key_secret_id"
            data = {**data, field: f"secret:{app}"}
            self.shared[f"secret:{app}"] = secret
        self._published.setdefault(endpoint, {})[app] = json.dumps(data)

    def unrelate(self, endpoint: str, app: str) -> None:
        del self._published[endpoint][app]

    def run(self, **options: Any) -> Report:
        base = self.app.base(
            {endpoint: tuple(sorted(apps)) for endpoint, apps in self._published.items()}
        )
        for need in self.app.recipe.needs:
            published = self._published.get(need.endpoint, {})
            base[Peers[need.model]] = gather_peers(
                need, published.items(), lambda secret_id: self.shared.get(secret_id)
            )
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
