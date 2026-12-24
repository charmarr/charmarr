# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import json
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from http.client import HTTPConnection
from pathlib import Path

import pytest

from arrna import Blocked, Peer, Peers
from arrna.ports import HttpResponse, PortError
from arrna.testing import App
from genes import crowsnest
from genes.crowsnest import _graph_server
from genes.crowsnest.facts import SloCatalog
from genes.topology import CrowsnestData

EDGE = 'charmarr_relation_edge{relation="media-storage",from_app="radarr",to_app="storage"} 1\n'
BOUND = 'charmarr_relation_bound{relation="download-client",role="requires",required="true"} 0\n'


def member(app: str, model: str = "media") -> Peer[CrowsnestData]:
    url = f"http://{app}.{model}.svc.cluster.local:9099/metrics"
    return Peer(app=app, data=CrowsnestData(topology_url=url, app_name=app, model_name=model))


class Crowsnest:
    def __init__(self, *members: Peer[CrowsnestData]) -> None:
        self.app = App("crowsnest", [crowsnest.FLEET])
        self.members = members
        self.pages: dict[str, str] = {}
        self.asked: list[str] = []
        self.app.fakes.http.answer = self._answer

    def _answer(self, method: str, url: str, body: object) -> HttpResponse:
        self.asked.append(url)
        if url not in self.pages:
            raise PortError("No answer")
        return HttpResponse(status=200, body=self.pages[url])

    def run(self) -> None:
        base = self.app.base()
        base[Peers[CrowsnestData]] = Peers[CrowsnestData](ready=self.members)
        self.app.run(base)

    def graph(self) -> dict[str, list[dict[str, object]]]:
        return json.loads(self.app.fakes.process.files["graph.json"])


def test_the_graph_of_what_answers_is_served_and_the_server_started() -> None:
    fleet = Crowsnest(member("radarr"), member("storage"))
    fleet.pages["http://radarr.media.svc.cluster.local:9099/metrics"] = EDGE + BOUND

    fleet.run()

    graph = fleet.graph()
    assert [(e["source"], e["target"]) for e in graph["edges"]] == [
        ("media/radarr", "media/storage")
    ]
    assert {n["id"]: n["title"] for n in graph["nodes"]}["media/storage"] == "offline"
    command = fleet.app.fakes.process.commands["graph"]
    assert command[-2:] == ("9098", "/fake/graph.json")


def test_each_member_is_asked_once_per_run() -> None:
    fleet = Crowsnest(member("radarr"), member("storage"))

    fleet.run()

    assert fleet.asked == [
        "http://radarr.media.svc.cluster.local:9099/metrics",
        "http://storage.media.svc.cluster.local:9099/metrics",
    ]


def test_a_second_run_writes_nothing() -> None:
    fleet = Crowsnest(member("radarr"))
    fleet.pages["http://radarr.media.svc.cluster.local:9099/metrics"] = EDGE
    fleet.run()
    writes = fleet.app.fakes.writes

    fleet.run()

    assert fleet.app.fakes.writes == writes


def test_a_member_without_a_published_name_is_named_by_its_service() -> None:
    old = Peer(
        app="sonarr",
        data=CrowsnestData(topology_url="http://sonarr.media.svc.cluster.local:9099/metrics"),
    )
    fleet = Crowsnest(old)

    fleet.run()

    assert [n["mainstat"] for n in fleet.graph()["nodes"]] == ["sonarr"]


def test_the_catalogue_blocks_the_charm_only_when_it_is_invalid() -> None:
    assert crowsnest.slos(SloCatalog()).status is None
    status = crowsnest.slos(SloCatalog(error="no slos")).status
    assert status == Blocked(reason="SLO catalog invalid: no slos")


@pytest.fixture
def server(tmp_path: Path) -> Iterator[Callable[[str], tuple[int, bytes]]]:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    data = tmp_path / "graph.json"
    script = str(_graph_server.__file__)
    process = subprocess.Popen([sys.executable, script, str(port), str(data)])
    connection = HTTPConnection("127.0.0.1", port, timeout=2)

    def get(path: str) -> tuple[int, bytes]:
        connection.request("GET", path)
        response = connection.getresponse()
        return response.status, response.read()

    try:
        for _ in range(100):
            try:
                connection.connect()
                break
            except ConnectionRefusedError:
                time.sleep(0.05)
        yield get
    finally:
        connection.close()
        process.terminate()
        process.wait()


def test_the_server_serves_the_graph_the_schema_and_its_health(
    server: Callable[[str], tuple[int, bytes]], tmp_path: Path
) -> None:
    assert server("/api/health") == (200, b'"ok"')
    assert json.loads(server("/api/graph/fields")[1])["nodes_fields"][0]["field_name"] == "id"
    assert json.loads(server("/api/graph/data")[1]) == {"nodes": [], "edges": []}

    (tmp_path / "graph.json").write_text('{"nodes": [{"id": "a"}], "edges": []}')
    assert json.loads(server("/api/graph/data")[1]) == {"nodes": [{"id": "a"}], "edges": []}
    assert server("/nothing")[0] == 404
