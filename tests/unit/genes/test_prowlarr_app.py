# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from prowlarr_like import Prowlarr


def test_first_run_configures_and_starts_prowlarr_as_a_fixed_user(prowlarr: Prowlarr) -> None:
    report = prowlarr.settle()

    assert prowlarr.api.setting("ApiKey") == prowlarr.fakes.secrets.stored["api-key"]["api-key"]
    assert prowlarr.api.setting("Port") == "9696"
    assert prowlarr.api.setting("UrlBase") == "/prowlarr"
    assert prowlarr.fakes.files.owners["prowlarr", "/config/config.xml"] == (1000, 1000)
    assert prowlarr.fakes.services.running("prowlarr", "prowlarr")
    assert ":1000:1000:" in prowlarr.file("/etc/passwd")
    assert report.blocked == report.waiting == ()


def test_the_exporter_asks_prowlarr_for_no_queue(prowlarr: Prowlarr) -> None:
    prowlarr.settle()

    assert "/queue" not in prowlarr.api.paths
    environment = prowlarr.fakes.services.plan("scraparr")["services"]["scraparr"]["environment"]
    assert environment["PROWLARR_URL"] == "http://localhost:9696"
    assert environment["PROWLARR_API_KEY"] == prowlarr.fakes.secrets.stored["api-key"]["api-key"]


def test_nothing_is_written_when_nothing_changed(prowlarr: Prowlarr) -> None:
    prowlarr.settle()
    writes = prowlarr.fakes.writes

    prowlarr.run()

    assert prowlarr.fakes.writes == writes


def test_waits_for_prowlarr_to_answer(prowlarr: Prowlarr) -> None:
    prowlarr.api.status = 503

    report = prowlarr.settle()

    assert report.waiting == ("Waiting for workload",)
