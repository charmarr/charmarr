# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from datetime import timedelta

from arrna.ports import ExecResult
from genes.recyclarr.handlers import point_at
from radarr_like import Radarr

BINARY = "/app/recyclarr/recyclarr"
TEMPLATE = (
    "radarr:\n  uhd:\n    base_url: Put your Radarr URL here\n    api_key: Put your API key here\n"
)


def four_k(radarr: Radarr) -> Radarr:
    from genes.root_folder.facts import LibrarySettings

    radarr.app.settings[LibrarySettings] = LibrarySettings(variant="4k")
    path = "/config/configs/uhd-bluray-web.yml"
    radarr.fakes.files.write("recyclarr", path, TEMPLATE, uid=0, gid=0, mode=0o600)
    return radarr


def syncs(radarr: Radarr) -> int:
    return radarr.fakes.exec.calls.count((BINARY, "sync"))


def test_variant_default_is_synced_into_the_app(radarr: Radarr) -> None:
    four_k(radarr).settle()

    assert (BINARY, "config", "create", "--template", "uhd-bluray-web") in radarr.fakes.exec.calls
    assert syncs(radarr) == 1
    config = radarr.file("/config/configs/uhd-bluray-web.yml", "recyclarr")
    assert "base_url: http://localhost:7878/radarr\n" in config
    assert f"api_key: {radarr.arr.setting('ApiKey')}\n" in config


def test_sync_repeats_after_a_day_or_when_asked(radarr: Radarr) -> None:
    four_k(radarr).settle()

    radarr.run()
    assert syncs(radarr) == 1

    radarr.fakes.clock.advance(timedelta(days=1))
    radarr.run()
    radarr.run(rerun=["recyclarr"])
    assert syncs(radarr) == 3


def test_standard_has_no_profiles_to_sync(radarr: Radarr) -> None:
    radarr.settle()

    assert syncs(radarr) == 0


def test_failed_sync_is_reported_and_tried_again(radarr: Radarr) -> None:
    four_k(radarr)
    radarr.fakes.exec.results[BINARY, "sync"] = ExecResult(code=1)

    report = radarr.settle()
    tried = syncs(radarr)
    radarr.run()

    assert "Recyclarr failed: sync exited 1" in report.waiting
    assert syncs(radarr) == tried + 1


def test_only_the_placeholders_change() -> None:
    config = "a:\n  base_url: x\n  api_key: y\n  other: base_url\n"

    assert (
        point_at(config, "http://u", "k")
        == "a:\n  base_url: http://u\n  api_key: k\n  other: base_url\n"
    )
