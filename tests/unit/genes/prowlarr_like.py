# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""A Prowlarr-like recipe on in-memory fakes, and a fake Prowlarr API."""

import json
import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from arrna import Fact, Gene, Peers, Report
from arrna._peers import gather_peers
from arrna.ports import HttpResponse, PortError
from arrna.testing import App
from genes import (
    applications,
    arr_app,
    arr_exporter,
    flaresolverr_client,
    ingress,
    platform,
    topology,
    vpn_client,
)
from genes.arr_app.facts import Arr
from genes.ingress.facts import IngressUrl

ARR = Arr(
    name="prowlarr",
    container="prowlarr",
    port=9696,
    command="/app/prowlarr/bin/Prowlarr -nobrowser -data=/config",
    api_version="v1",
)
CONTAINERS = ("prowlarr", "scraparr")


def recipe() -> list[Gene]:
    return [
        ingress.gene(port=9696),
        arr_app.run_as(uid=1000, gid=1000),
        arr_app.gene(ARR),
        arr_app.readiness(ARR),
        applications.gene(port=9696, api_key="api-key"),
        flaresolverr_client.GENE,
        arr_exporter.gene(container="scraparr", prefix="PROWLARR", app_port=9696, queue=False),
        topology.gene((topology.Relation(name="media-indexer", role="provides"),)),
        vpn_client.GENE,
        platform.GENE,
    ]


class FakeProwlarr:
    """Answers while the service runs with the key and URL base in its config.xml."""

    def __init__(self, app: App) -> None:
        self._app = app
        self.applications: dict[int, dict[str, Any]] = {}
        self.proxies: dict[int, dict[str, Any]] = {}
        self.tags: list[dict[str, Any]] = []
        self.commands: list[dict[str, Any]] = []
        self.status = 200
        self.broken: set[tuple[str, str]] = set()
        self.proxy_update_status = 202
        self.proxy_update_attempts = 0
        self.timed_out_posts = 0
        self._saving: list[dict[str, Any]] = []
        self.paths: list[str] = []
        self._ids = iter(range(1, 1000))

    def setting(self, name: str) -> str | None:
        config = self._app.fakes.files.read("prowlarr", "/config/config.xml") or ""
        found = re.search(rf"<{name}>([^<]*)</{name}>", config)
        return found.group(1) if found else None

    @property
    def forced_syncs(self) -> int:
        return len(self.commands)

    def answer(self, method: str, url: str, body: Any) -> HttpResponse:
        if not self._app.fakes.services.running("prowlarr", "prowlarr"):
            raise PortError("Connection refused")
        prefix = f"{self.setting('UrlBase') or ''}/api/v1"
        path = urlsplit(url).path
        if not path.startswith(prefix):
            return HttpResponse(status=404)
        self.paths.append(path.removeprefix(prefix))
        return self._route(method, path.removeprefix(prefix).split("/")[1:], body)

    def _route(self, method: str, path: list[str], body: Any) -> HttpResponse:
        match method, path:
            case _ if self.status != 200:
                return HttpResponse(status=self.status)
            case _ if (method, path[0]) in self.broken:
                return HttpResponse(status=500)
            case "GET", ["config", "host"]:
                return _ok({"port": 9696})
            case "GET", ["applications"]:
                return _ok([masked(a) for a in self.applications.values()])
            case "POST", ["applications"]:
                return _ok(self._add(self.applications, body))
            case "PUT", ["applications", number]:
                self.applications[int(number)] = body
                return _ok(body)
            case "DELETE", ["applications", number]:
                del self.applications[int(number)]
                return HttpResponse(status=200)
            case "GET", ["tag"]:
                return _ok(self.tags)
            case "POST", ["tag"]:
                self.tags.append({"id": next(self._ids), **body})
                return _ok(self.tags[-1])
            case "GET", ["indexerProxy"]:
                return _ok(list(self.proxies.values()))
            case "POST", ["indexerProxy"]:
                # A slow save lands only after the charm has looked again.
                for slow in self._saving:
                    self._add(self.proxies, slow)
                self._saving.clear()
                if self.timed_out_posts:
                    self.timed_out_posts -= 1
                    self._saving.append(body)
                    raise PortError("No answer from localhost:9696 (ReadTimeout)")
                return _ok(self._add(self.proxies, body))
            case "PUT", ["indexerProxy", number]:
                self.proxy_update_attempts += 1
                if self.proxy_update_status < 300:
                    self.proxies[int(number)] = body
                    return _ok(body)
                return HttpResponse(status=self.proxy_update_status)
            case "DELETE", ["indexerProxy", number]:
                del self.proxies[int(number)]
                return HttpResponse(status=200)
            case "POST", ["command"]:
                self.commands.append(body)
                return _ok({"name": body["name"]})
        return HttpResponse(status=404)

    def _add(self, items: dict[int, dict[str, Any]], body: dict[str, Any]) -> dict[str, Any]:
        number = next(self._ids)
        items[number] = {**body, "id": number}
        return items[number]


def masked(item: dict[str, Any]) -> dict[str, Any]:
    fields = [
        {**field, "value": "********"} if field["name"] == "apiKey" else field
        for field in item.get("fields", [])
    ]
    return {**item, "fields": fields}


def _ok(body: Any) -> HttpResponse:
    return HttpResponse(status=200, body=json.dumps(body))


class Prowlarr:
    """The recipe, its fakes, and what is related to it."""

    def __init__(self, *, leader: bool = True) -> None:
        self.app = App("prowlarr", recipe(), containers=CONTAINERS, leader=leader, model="media")
        self.api = FakeProwlarr(self.app)
        self.app.fakes.http.answer = self.api.answer
        self.ingress = IngressUrl()
        self.facts: dict[type[Fact], Fact] = {}
        self._published: dict[str, dict[str, str]] = {}
        self._secrets: dict[str, Mapping[str, str]] = {}

    def relate(
        self,
        endpoint: str,
        app: str,
        data: Mapping[str, Any] | str,
        secrets: Mapping[str, Mapping[str, str]] | None = None,
    ) -> None:
        text = data if isinstance(data, str) else json.dumps(data)
        self._published.setdefault(endpoint, {})[app] = text
        self._secrets.update(secrets or {})

    def unrelate(self, endpoint: str, app: str) -> None:
        del self._published[endpoint][app]

    def run(self, **options: Any) -> Report:
        base = self.app.base(
            {endpoint: tuple(sorted(apps)) for endpoint, apps in self._published.items()}
        )
        base[IngressUrl] = self.ingress
        for need in self.app.recipe.needs:
            published = self._published.get(need.endpoint, {})
            base[Peers[need.model]] = gather_peers(need, published.items(), self._secrets.get)
        base.update(self.facts)
        return self.app.run(base, **options)

    def settle(self) -> Report:
        """Run like Juju would: again after the pod restarted, until nothing changes."""
        for _ in range(5):
            report = self.run()
            if report.pod_outdated:
                self.app.fakes.kube.restart_pod("prowlarr")
            elif not report.changed:
                return report
        raise AssertionError("Still changing")

    @property
    def fakes(self) -> Any:
        return self.app.fakes

    def file(self, path: str, container: str = "prowlarr") -> str:
        return self.fakes.files.read(container, path) or ""
