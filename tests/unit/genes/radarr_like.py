# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""A Radarr-like recipe on in-memory fakes, and a fake *arr API."""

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
    arr_app,
    arr_exporter,
    download_clients,
    indexer_client,
    ingress,
    media_manager,
    platform,
    recyclarr,
    root_folder,
    storage_client,
    topology,
    vpn_client,
)
from genes.arr_app.facts import Arr
from genes.ingress.facts import IngressUrl

ARR = Arr(
    name="radarr",
    container="radarr",
    port=7878,
    command="/app/radarr/bin/Radarr -nobrowser -data=/config",
)
CONTAINERS = ("radarr", "recyclarr", "scraparr")


def recipe() -> list[Gene]:
    return [
        storage_client.gene(containers=("radarr",)),
        ingress.gene(port=7878),
        arr_app.gene(ARR),
        arr_app.readiness(ARR),
        download_clients.gene(manager="radarr", category_field="movieCategory"),
        root_folder.gene(
            container="radarr",
            folders={"standard": "/data/media/movies", "4k": "/data/movies-uhd"},
        ),
        recyclarr.gene(container="recyclarr", defaults={"4k": "uhd-bluray-web"}),
        media_manager.gene(manager="radarr", port=7878, api_key="api-key"),
        indexer_client.gene(manager="radarr", port=7878, api_key="api-key"),
        arr_exporter.gene(container="scraparr", prefix="RADARR", app_port=7878),
        topology.gene(
            (
                topology.Relation(name="media-storage", role="requires", required=True),
                topology.Relation(name="media-manager", role="provides"),
            )
        ),
        vpn_client.GENE,
        platform.GENE,
    ]


class FakeArr:
    """Answers while the service runs with the key and URL base in its config.xml."""

    def __init__(self, app: App) -> None:
        self._app = app
        self.clients: dict[int, dict[str, Any]] = {}
        self.folders: list[dict[str, Any]] = []
        self.queue: list[dict[str, Any]] = []
        self.status = 200
        # Radarr can save a client yet answer the POST after our timeout.
        self.timed_out_posts = 0
        self._saving: list[dict[str, Any]] = []
        self._ids = iter(range(1, 1000))
        self._started = 0
        self._base = ""

    def setting(self, name: str) -> str | None:
        config = self._app.fakes.files.read("radarr", "/config/config.xml") or ""
        found = re.search(rf"<{name}>([^<]*)</{name}>", config)
        return found.group(1) if found else None

    def answer(self, method: str, url: str, body: Any) -> HttpResponse:
        if not self._app.fakes.services.running("radarr", "radarr"):
            raise PortError("Connection refused")
        # Like Radarr, it reads its URL base when it starts, and redirects what is outside it.
        started = self._app.fakes.services.restarts.count("radarr")
        if started != self._started:
            self._started, self._base = started, self.setting("UrlBase") or ""
        prefix = f"{self._base}/api/v3"
        path = urlsplit(url).path
        if not path.startswith(prefix):
            return HttpResponse(status=307)
        return self._route(method, path.removeprefix(prefix).split("/")[1:], body)

    def _route(self, method: str, path: list[str], body: Any) -> HttpResponse:
        match method, path:
            case _ if self.status != 200:
                return HttpResponse(status=self.status)
            case "GET", ["config", "host"]:
                return _ok({"port": 7878})
            case "GET", ["qualityprofile"]:
                return _ok([{"id": 1, "name": "Any", "items": []}])
            case "GET", ["queue"]:
                return _ok({"records": self.queue})
            case "GET", ["downloadclient"]:
                return _ok([masked(client) for client in self.clients.values()])
            case "POST", ["downloadclient"]:
                # A slow save lands only after the charm has looked again.
                for slow in self._saving:
                    number = next(self._ids)
                    self.clients[number] = {**slow, "id": number}
                self._saving.clear()
                if self.timed_out_posts:
                    self.timed_out_posts -= 1
                    self._saving.append(body)
                    raise PortError("No answer from localhost:7878 (ReadTimeout)")
                number = next(self._ids)
                self.clients[number] = {**body, "id": number}
                return _ok(self.clients[number])
            case "PUT", ["downloadclient", number]:
                self.clients[int(number)] = body
                return _ok(body)
            case "DELETE", ["downloadclient", number]:
                del self.clients[int(number)]
                return HttpResponse(status=200)
            case "GET", ["rootfolder"]:
                return _ok(self.folders)
            case "POST", ["rootfolder"]:
                self.folders.append({"id": next(self._ids), **body})
                return _ok(self.folders[-1])
        return HttpResponse(status=404)


# Radarr never shows a stored secret back.
SECRET_FIELDS = ("apiKey", "password")


def masked(client: dict[str, Any]) -> dict[str, Any]:
    fields = [
        {**field, "value": "********"} if field["name"] in SECRET_FIELDS else field
        for field in client.get("fields", [])
    ]
    return {**client, "fields": fields}


def _ok(body: Any) -> HttpResponse:
    return HttpResponse(status=200, body=json.dumps(body))


class Radarr:
    """The recipe, its fakes, and what is related to it."""

    def __init__(self, *, leader: bool = True) -> None:
        self.app = App("radarr", recipe(), containers=CONTAINERS, leader=leader, model="media")
        self.arr = FakeArr(self.app)
        self.app.fakes.http.answer = self.arr.answer
        self.ingress = IngressUrl()
        self.facts: dict[type[Fact], Fact] = {}
        self._published: dict[str, dict[str, str]] = {}
        self._secrets: dict[str, Mapping[str, str]] = {}
        self.relate("media-storage", "storage", {"pvc_name": "shared", "puid": 1001, "pgid": 1002})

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
                self.app.fakes.kube.restart_pod("radarr")
            elif not report.changed:
                return report
        raise AssertionError("Still changing")

    @property
    def fakes(self) -> Any:
        return self.app.fakes

    def file(self, path: str, container: str = "radarr") -> str:
        return self.fakes.files.read(container, path) or ""
