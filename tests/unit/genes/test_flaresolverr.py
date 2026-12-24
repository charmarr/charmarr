# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import pytest

from arrna import Gene
from arrna.ports import HttpResponse, PortError
from arrna.testing import App
from genes import flaresolverr
from genes.flaresolverr.facts import FlareSolverrSettings

URL = "http://flaresolverr.media.svc.cluster.local:8191"


class FlareSolverr:
    def __init__(self, settings: FlareSolverrSettings | None = None) -> None:
        genes: list[Gene] = [flaresolverr.GENE, flaresolverr.READINESS]
        self.app = App(
            "flaresolverr",
            genes,
            settings=[settings] if settings else [],
            containers=(flaresolverr.CONTAINER,),
            model="media",
        )
        self.fakes = self.app.fakes
        self.up = True
        self.fakes.http.answer = self._answer

    def _answer(self, method: str, url: str, body: object) -> HttpResponse:
        if not self.up or not self.fakes.services.running("flaresolverr", "flaresolverr"):
            raise PortError("Connection refused")
        return HttpResponse(status=200 if url.endswith("/health") else 404)

    def settle(self):
        for _ in range(4):
            report = self.app.run()
            if not report.changed:
                return report
        raise AssertionError("Still changing")

    @property
    def published(self) -> dict[str, object]:
        return dict(self.fakes.relations.published.get("flaresolverr", {}))


@pytest.fixture
def flare() -> FlareSolverr:
    return FlareSolverr()


def test_runs_with_the_settings_and_native_metrics(flare: FlareSolverr) -> None:
    flare = FlareSolverr(FlareSolverrSettings(log_level="debug", timeout=30000))

    flare.settle()

    service = flare.fakes.services.plan("flaresolverr")["services"]["flaresolverr"]
    assert service["command"] == "python -u /app/flaresolverr.py"
    assert service["environment"] == {
        "LOG_LEVEL": "DEBUG",
        "BROWSER_TIMEOUT": "30000",
        "TZ": "UTC",
        "PROMETHEUS_ENABLED": "true",
        "PROMETHEUS_PORT": "8192",
    }


def test_kubernetes_asks_both_the_app_and_its_metrics(flare: FlareSolverr) -> None:
    flare.settle()

    checks = flare.fakes.services.plan("flaresolverr")["checks"]
    assert {name: c["http"]["url"] for name, c in checks.items()} == {
        "flaresolverr-ready": "http://localhost:8191/health",
        "flaresolverr-metrics-ready": "http://localhost:8192/metrics",
    }


def test_publishes_its_url_once_it_answers(flare: FlareSolverr) -> None:
    report = flare.settle()

    assert flare.published == {"url": URL}
    assert report.waiting == ()


def test_waits_and_says_nothing_while_it_does_not_answer(flare: FlareSolverr) -> None:
    flare.settle()
    flare.up = False
    flare.fakes.relations.published.clear()

    report = flare.settle()

    assert flare.published == {}
    assert report.waiting == ("Waiting for workload",)


def test_a_second_run_writes_nothing(flare: FlareSolverr) -> None:
    flare.settle()
    writes = flare.fakes.writes

    flare.settle()

    assert flare.fakes.writes == writes
