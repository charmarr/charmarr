# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""A SABnzbd-like recipe on in-memory fakes, and a fake SABnzbd API."""

import json
import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import parse_qs, urlsplit

from arrna import Fact, Gene, Peers, Report
from arrna._peers import gather_peers
from arrna.ports import HttpResponse, PortError
from arrna.testing import App
from genes import arr_app, ingress, platform, sabnzbd, topology, vpn_client
from genes.ingress.facts import IngressUrl
from genes.sabnzbd.ini import normal
from genes.vpn_client.facts import EgressSettings

CONTAINERS = ("sabnzbd", "sabnzbd-exporter")
INI = "/config/sabnzbd.ini"


def recipe() -> list[Gene]:
    return [
        ingress.gene(port=8080),
        arr_app.run_as(uid=1000, gid=1000),
        vpn_client.gene(kill_switch=True, required=True),
        vpn_client.UNSAFE_MODE_GAUGE,
        sabnzbd.gene(),
        sabnzbd.readiness(),
        sabnzbd.exporter(),
        topology.gene((topology.Relation(name="download-client", role="provides"),)),
        platform.GENE,
    ]


class FakeSabnzbd:
    """Answers while the service runs, with the key in its sabnzbd.ini."""

    def __init__(self, app: App) -> None:
        self._app = app
        self.misc: dict[str, str] = {}
        self.categories: dict[str, str] = {}
        self.slots: list[dict[str, str]] = []
        self.down = False
        self.accepts: str | None = None
        self.writes: list[dict[str, str]] = []

    def key(self) -> str | None:
        content = self._app.fakes.files.read("sabnzbd", INI) or ""
        for line in content.splitlines():
            if line.startswith("api_key"):
                return line.split("=", 1)[1].strip()
        return None

    def answer(self, method: str, url: str, body: Any) -> HttpResponse:
        if self.down or not self._app.fakes.services.running("sabnzbd", "sabnzbd"):
            raise PortError("Connection refused")
        parts = urlsplit(url)
        query = {name: values[0] for name, values in parse_qs(parts.query).items()}
        if parts.path != "/api":
            return HttpResponse(status=404)
        if query["mode"] == "version":
            return _ok({"version": "5.1.3"})
        if query.get("apikey") != (self.accepts or self.key()):
            return _ok({"status": False, "error": "API Key Incorrect"})
        match query["mode"]:
            case "queue":
                return _ok({"queue": {"slots": self.slots}})
            case "get_config":
                categories = [{"name": n, "dir": d} for n, d in self.categories.items()]
                return _ok({"config": {"misc": self.misc, "categories": categories}})
            case "set_config":
                self.writes.append(query)
                if query["section"] == "misc":
                    self.misc[query["keyword"]] = query["value"]
                else:
                    self.categories[query["keyword"]] = query["dir"]
                return _ok({"status": True})
        return HttpResponse(status=404)


def _ok(body: Any) -> HttpResponse:
    return HttpResponse(status=200, body=json.dumps(body))


class Sabnzbd:
    """The recipe, its fakes, and what is related to it."""

    def __init__(self, *, unsafe_mode: bool = False) -> None:
        self.app = App(
            "sabnzbd",
            recipe(),
            containers=CONTAINERS,
            model="media",
            settings=[EgressSettings(unsafe_mode=unsafe_mode)],
        )
        self.app.fakes.files.make_dir("sabnzbd", "/config", uid=0, gid=0)
        self.app.fakes.kube.objects["EndpointSlice", "kubernetes"] = {
            "metadata": {
                "name": "kubernetes",
                "namespace": "default",
                "labels": {"kubernetes.io/service-name": "kubernetes"},
            },
            "endpoints": [{"addresses": ["192.168.0.132"]}],
            "ports": [{"name": "https", "port": 6443}],
        }
        self.api = FakeSabnzbd(self.app)
        self.app.fakes.http.answer = self.api.answer
        self.facts: dict[type[Fact], Fact] = {}
        self.ingress = IngressUrl()
        self._published: dict[str, dict[str, str]] = {}

    def relate(self, endpoint: str, app: str, data: Mapping[str, Any] | str) -> None:
        text = data if isinstance(data, str) else json.dumps(data)
        self._published.setdefault(endpoint, {})[app] = text

    def unrelate(self, endpoint: str, app: str) -> None:
        del self._published[endpoint][app]

    def run(self, **options: Any) -> Report:
        base = self.app.base(
            {endpoint: tuple(sorted(apps)) for endpoint, apps in self._published.items()}
        )
        base[IngressUrl] = self.ingress
        for need in self.app.recipe.needs:
            published = self._published.get(need.endpoint, {})
            base[Peers[need.model]] = gather_peers(need, published.items(), lambda _: None)
        base.update(self.facts)
        return self.app.run(base, **options)

    def settle(self) -> Report:
        """Run like Juju would: again after the pod restarted, until nothing changes."""
        for _ in range(5):
            report = self.run()
            if report.pod_outdated:
                self.app.fakes.kube.restart_pod("sabnzbd")
            elif not report.changed:
                return report
        raise AssertionError("Still changing")

    @property
    def fakes(self) -> Any:
        return self.app.fakes

    def ini(self) -> str:
        return self.fakes.files.read("sabnzbd", INI) or ""

    def misc(self) -> dict[str, tuple[str, ...]]:
        """The `[misc]` keys of the ini, as SABnzbd would read them."""
        found: dict[str, tuple[str, ...]] = {}
        section = ""
        for line in self.ini().splitlines():
            if header := re.match(r"\[([^\[\]]+)\]", line):
                section = header[1]
            elif (key := re.match(r"(\w+)\s*=\s*(.*)", line)) and section == "misc":
                found[key[1]] = normal(key[2])
        return found
