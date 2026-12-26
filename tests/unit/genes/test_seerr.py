# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import json

import pytest
from pydantic import SecretStr
from seerr_like import Seerr

from arrna.ports import HttpResponse
from arrna.testing import FakeFiles, FakeHttp
from genes.seerr import config
from genes.seerr.client import jellyfin_id
from genes.seerr.effects import SettingsJson
from genes.seerr.facts import SETTINGS_JSON
from genes.seerr.handlers import settings_json

EFFECT = SettingsJson(
    container="seerr", path=SETTINGS_JSON, api_key=SecretStr("juju"), uid=1234, gid=5678
)


def manager(name: str, kind: str, folder: str, variant: str = "standard") -> dict[str, object]:
    return {
        "api_url": f"http://{name}:7878",
        "manager": kind,
        "instance_name": name,
        "quality_profiles": [{"id": 1, "name": "Any"}],
        "root_folders": [folder],
        "variant": variant,
    }


@pytest.fixture
def seerr() -> Seerr:
    return Seerr()


def stored(seerr: Seerr) -> str:
    return seerr.fakes.secrets.stored["api-key"]["api-key"]


def jellyfin(seerr: Seerr, *libraries: str, login: tuple[str, str] = ("charmarr", "pw")) -> None:
    seerr.api.jellyfin_users[("charmarr", "pw")] = True
    seerr.api.jellyfin_libraries = [{"id": i} for i in libraries]
    seerr.relate(
        "media-server",
        "jellyfin",
        {"name": "jellyfin", "api_url": "https://jf:8920", "server": "jellyfin"},
        {"username": login[0], "password": login[1]},
    )


def by_hand(seerr: Seerr, server: int) -> None:
    settings = seerr.api.settings
    settings["main"]["mediaServerType"] = server
    seerr.api.save(settings)
    seerr.api.admin, seerr.api.initialized = "person", True


# --- the key


def test_the_key_seerr_made_is_adopted_and_nothing_is_written_for_it(seerr: Seerr) -> None:
    seerr.settle()

    assert stored(seerr) == seerr.api.settings["main"]["apiKey"]
    assert seerr.fakes.http.writes == 0


def test_juju_wins_over_a_key_changed_in_settings_and_other_settings_stay(seerr: Seerr) -> None:
    seerr.settle()
    owned = stored(seerr)
    settings = seerr.api.settings
    settings["main"].update(apiKey="other", applicationTitle="Mine")
    seerr.api.save(settings)

    seerr.settle()

    assert seerr.api.settings["main"] == {
        "apiKey": owned,
        "mediaServerType": 4,
        "applicationTitle": "Mine",
    }
    assert seerr.fakes.files.owners["seerr", SETTINGS_JSON] == (1000, 1000)
    assert seerr.api.key == owned


def test_rotation_makes_a_random_key_and_seerr_restarts_with_it(seerr: Seerr) -> None:
    seerr.settle()
    old = stored(seerr)

    seerr.run(rotate=["api-key"])
    seerr.settle()

    assert stored(seerr) != old
    assert seerr.api.settings["main"]["apiKey"] == stored(seerr) == seerr.api.key


def test_no_key_while_seerr_has_not_written_one(seerr: Seerr) -> None:
    seerr.api.down = True

    report = seerr.run()

    assert "Waiting for Seerr to write its API key" in report.waiting
    assert "api-key" not in seerr.fakes.secrets.stored


def test_a_settings_file_that_is_not_json_gives_no_key() -> None:
    assert config.api_key("{") is None
    assert config.api_key("[]") is None
    assert config.api_key('{"main": {"apiKey": 3}}') is None
    assert config.media_server('{"main": {"mediaServerType": 9}}') is None


def test_the_key_is_put_into_the_file_for_the_app_user() -> None:
    files = FakeFiles()
    files.write(
        "seerr", SETTINGS_JSON, '{"main": {"apiKey": "old"}, "x": 1}', uid=0, gid=0, mode=0
    )

    assert settings_json(EFFECT, files)

    assert json.loads(files.content["seerr", SETTINGS_JSON]) == {
        "main": {"apiKey": "juju"},
        "x": 1,
    }
    assert files.owners["seerr", SETTINGS_JSON] == (1234, 5678)
    writes = files.writes
    assert not settings_json(EFFECT, files)
    assert files.writes == writes


def test_nothing_is_written_before_seerr_made_its_file() -> None:
    files = FakeFiles()

    assert not settings_json(EFFECT, files)
    assert files.writes == 0


def test_a_file_that_is_not_json_is_reported() -> None:
    files = FakeFiles()
    files.write("seerr", SETTINGS_JSON, "{", uid=0, gid=0, mode=0)

    with pytest.raises(Exception, match="not valid JSON"):
        settings_json(EFFECT, files)


# --- setup


def test_setup_without_a_media_server_waits_for_a_person(seerr: Seerr) -> None:
    report = seerr.settle()

    assert "Complete setup in web UI" in report.waiting
    assert seerr.fakes.http.writes == 0


def test_jellyfin_setup_enables_every_library_and_uses_its_address(seerr: Seerr) -> None:
    jellyfin(seerr, "a", "b")

    report = seerr.settle()

    assert seerr.api.initialized and seerr.api.enabled == ["a", "b"]
    assert seerr.api.admin == "charmarr"
    assert report.waiting == report.blocked == ()
    assert ("POST", "http://localhost:5055/api/v1/auth/jellyfin") in seerr.fakes.http.calls


def test_jellyfin_without_libraries_still_finishes_setup(seerr: Seerr) -> None:
    jellyfin(seerr)

    seerr.settle()

    assert seerr.api.initialized and seerr.api.enabled == []


def test_jellyfin_without_its_login_leaves_setup_to_a_person(seerr: Seerr) -> None:
    seerr.relate(
        "media-server",
        "jellyfin",
        {"name": "jellyfin", "api_url": "http://jf", "server": "jellyfin"},
    )

    report = seerr.settle()

    assert "Complete setup in web UI" in report.waiting
    assert seerr.fakes.http.writes == 0


def test_an_interrupted_setup_does_not_log_in_twice(seerr: Seerr) -> None:
    jellyfin(seerr, "a")
    seerr.api.fail_on = "/settings/initialize"
    seerr.settle()
    logins = [c for c in seerr.fakes.http.calls if c[1].endswith("/auth/jellyfin")]

    seerr.api.fail_on = None
    seerr.settle()

    assert seerr.api.initialized
    assert [c for c in seerr.fakes.http.calls if c[1].endswith("/auth/jellyfin")] == logins


def test_a_setup_a_person_finished_is_left_alone(seerr: Seerr) -> None:
    seerr.settle()
    by_hand(seerr, 2)
    jellyfin(seerr, "a")
    writes = seerr.fakes.http.writes

    seerr.settle()

    assert seerr.api.enabled == [] and seerr.fakes.http.writes == writes


@pytest.mark.parametrize(("done", "related"), [(1, "jellyfin"), (2, "plex"), (3, "plex")])
def test_another_media_server_after_setup_blocks_and_changes_nothing(
    seerr: Seerr, done: int, related: str
) -> None:
    seerr.settle()
    by_hand(seerr, done)
    seerr.relate(
        "media-server", related, {"name": related, "api_url": "http://x", "server": related}
    )
    seerr.relate("media-manager", "radarr", manager("radarr", "radarr", "/m"), {"api-key": "k"})
    writes = seerr.fakes.http.writes

    report = seerr.run()

    assert len(report.blocked) == 1 and "cannot switch" in report.blocked[0]
    assert seerr.fakes.http.writes == writes


def test_a_replaced_jellyfin_blocks_and_changes_nothing(seerr: Seerr) -> None:
    jellyfin(seerr, "a")
    seerr.settle()
    seerr.api.jellyfin_id = "aa11bb22cc33dd44ee55ff6677889900"
    seerr.relate("media-manager", "radarr", manager("radarr", "radarr", "/m"), {"api-key": "k"})
    writes = seerr.fakes.http.writes

    report = seerr.run()

    assert report.blocked == ("Jellyfin was replaced, redeploy Seerr with its storage",)
    assert seerr.fakes.http.writes == writes


@pytest.mark.parametrize("answer", ["0F1E2D3C-4B5A-6978-8796-A5B4C3D2E1F0", None])
def test_the_same_or_a_silent_jellyfin_does_not_block(seerr: Seerr, answer: str | None) -> None:
    jellyfin(seerr, "a")
    seerr.settle()
    seerr.api.jellyfin_id = answer

    report = seerr.settle()

    assert report.blocked == ()
    assert ("GET", "https://jf:8920/System/Info/Public") in seerr.fakes.http.calls


@pytest.mark.parametrize(
    "answer",
    [
        HttpResponse(status=503),
        HttpResponse(status=200, body="<html>"),
        HttpResponse(status=200, body="[]"),
    ],
)
def test_a_jellyfin_answer_without_an_id_gives_none(answer: HttpResponse) -> None:
    http = FakeHttp()
    http.answer = lambda method, url, body: answer

    assert jellyfin_id(http, "http://jf/") is None
    assert http.calls == [("GET", "http://jf/System/Info/Public")]


def test_jellyfin_is_not_asked_for_its_id_before_setup_or_for_plex(seerr: Seerr) -> None:
    seerr.settle()
    seerr.api.save({**seerr.api.settings, "jellyfin": {"serverId": "old"}})
    seerr.relate(
        "media-server",
        "jellyfin",
        {"name": "jellyfin", "api_url": "http://jf", "server": "jellyfin"},
    )
    assert seerr.settle().blocked == ()

    seerr.unrelate("media-server", "jellyfin")
    by_hand(seerr, 1)
    seerr.relate(
        "media-server", "plex", {"name": "plex", "api_url": "http://px", "server": "plex"}
    )

    assert seerr.settle().blocked == ()
    assert not [c for c in seerr.fakes.http.calls if "localhost" not in c[1]]


# --- the media managers


def test_servers_follow_the_managers_and_defaults_stay_with_a_person(seerr: Seerr) -> None:
    seerr.settle()
    by_hand(seerr, 1)
    seerr.relate("media-manager", "radarr", manager("radarr", "radarr", "/m"), {"api-key": "k1"})
    seerr.relate(
        "media-manager",
        "radarr-4k",
        manager("radarr-4k", "radarr", "/4k", "4k"),
        {"api-key": "k2"},
    )
    seerr.relate(
        "media-manager", "sonarr", manager("sonarr", "sonarr", "/tv", "anime"), {"api-key": "k3"}
    )
    seerr.settle()
    radarr = {s["name"]: s for s in seerr.api.servers["radarr"]}
    radarr["radarr"]["activeProfileId"] = 9
    seerr.api.servers["radarr"].append(
        {"id": 5, "name": "mine", "is4k": False, "isDefault": False}
    )

    seerr.settle()

    final = {s["name"]: s for s in seerr.api.servers["radarr"]}
    assert set(final) == {"radarr", "radarr-4k"}
    assert final["radarr"]["activeProfileId"] == 9
    assert (final["radarr"]["isDefault"], final["radarr-4k"]["isDefault"]) == (True, True)
    assert seerr.api.servers["sonarr"][0]["isAnime"] is True
    assert seerr.api.servers["sonarr"][0]["enableSeasonFolders"] is True


def test_a_default_is_promoted_when_a_tier_has_none(seerr: Seerr) -> None:
    seerr.settle()
    by_hand(seerr, 1)
    seerr.relate("media-manager", "radarr", manager("radarr", "radarr", "/m"), {"api-key": "k1"})
    seerr.settle()
    seerr.api.servers["radarr"][0]["isDefault"] = False

    seerr.settle()

    assert seerr.api.servers["radarr"][0]["isDefault"] is True


def test_nothing_is_pruned_while_a_manager_has_not_published_yet(seerr: Seerr) -> None:
    seerr.settle()
    by_hand(seerr, 1)
    seerr.relate("media-manager", "radarr", manager("radarr", "radarr", "/m"), {"api-key": "k1"})
    seerr.settle()
    seerr.relate("media-manager", "new", {})

    seerr.settle()

    assert [s["name"] for s in seerr.api.servers["radarr"]] == ["radarr"]


def test_removing_the_last_manager_removes_the_servers(seerr: Seerr) -> None:
    seerr.settle()
    by_hand(seerr, 1)
    seerr.relate("media-manager", "radarr", manager("radarr", "radarr", "/m"), {"api-key": "k1"})
    seerr.settle()

    seerr.unrelate("media-manager", "radarr")
    seerr.settle()

    assert seerr.api.servers["radarr"] == []


def test_one_server_failing_leaves_the_others_and_is_reported(seerr: Seerr) -> None:
    seerr.settle()
    by_hand(seerr, 1)
    seerr.relate("media-manager", "radarr", manager("radarr", "radarr", "/m"), {"api-key": "k1"})
    seerr.api.fail_on = "/settings/sonarr"

    report = seerr.settle()

    assert [s["name"] for s in seerr.api.servers["radarr"]] == ["radarr"]
    assert report.failures


def test_a_server_that_cannot_be_added_is_reported_and_not_forgotten(seerr: Seerr) -> None:
    seerr.settle()
    by_hand(seerr, 1)
    seerr.relate("media-manager", "radarr", manager("radarr", "radarr", "/m"), {"api-key": "k1"})
    seerr.api.fail_on = "/settings/radarr"

    report = seerr.run()
    assert report.failures

    seerr.api.fail_on = None
    seerr.settle()
    assert [s["name"] for s in seerr.api.servers["radarr"]] == ["radarr"]


# --- what Seerr tells and measures


def test_the_media_managers_are_told_a_request_manager_uses_them(seerr: Seerr) -> None:
    seerr.relate("media-manager", "radarr", manager("radarr", "radarr", "/m"), {"api-key": "k"})
    seerr.settle()

    sent = seerr.fakes.relations.published["media-manager"]

    assert sent == {"requester": "seerr", "instance_name": "seerr"}


def test_request_counts_are_exposed_once_seerr_is_set_up(seerr: Seerr) -> None:
    seerr.settle()
    assert "charmarr_requests_total" not in str(seerr.fakes.process.files)
    by_hand(seerr, 1)

    seerr.settle()

    text = seerr.fakes.process.files["metrics.prom"]
    assert 'charmarr_requests_total{status="pending"} 1.0' in text
    assert "note" not in text


def test_the_readiness_check_asks_seerr_for_its_status(seerr: Seerr) -> None:
    seerr.settle()

    check = seerr.fakes.services.plans["seerr"]["checks"]["seerr-ready"]

    assert check["http"] == {"url": "http://localhost:5055/api/v1/status"}
