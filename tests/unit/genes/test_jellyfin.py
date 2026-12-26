# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import pytest
from jellyfin_like import Jellyfin

from arrna.testing import FakeFiles
from genes.jellyfin import config
from genes.jellyfin.effects import SystemXml
from genes.jellyfin.facts import SYSTEM_XML
from genes.jellyfin.handlers import system_xml

SEEDED = "<ServerConfiguration>\n  <EnableMetrics>false</EnableMetrics>\n</ServerConfiguration>\n"
EFFECT = SystemXml(container="jellyfin", path=SYSTEM_XML, uid=1234, gid=5678)


def manager(name: str, kind: str, folder: str) -> dict[str, object]:
    return {
        "api_url": f"http://{name}:7878",
        "api_key_secret_id": "secret:1",
        "manager": kind,
        "instance_name": name,
        "quality_profiles": [],
        "root_folders": [folder],
    }


@pytest.fixture
def jelly() -> Jellyfin:
    return Jellyfin()


def stored(jelly: Jellyfin, label: str) -> dict[str, str]:
    return jelly.fakes.secrets.stored[label]


# --- first-run setup


def test_first_run_completes_the_wizard_and_keeps_the_key_jellyfin_made(jelly: Jellyfin) -> None:
    report = jelly.settle()

    admin, key = stored(jelly, "admin-credentials"), stored(jelly, "api-key")["api-key"]
    assert jelly.api.completed
    assert jelly.api.user == (admin["username"], admin["password"])
    assert jelly.api.keys == {key: "charmarr"}
    assert report.blocked == report.waiting == ()


def test_an_interrupted_setup_goes_on_with_the_login_it_saved(jelly: Jellyfin) -> None:
    jelly.api.fail_on = "/Startup/Complete"
    jelly.settle()
    saved = stored(jelly, "admin-credentials")
    assert not jelly.api.completed
    assert "api-key" not in jelly.fakes.secrets.stored

    jelly.api.fail_on = None
    report = jelly.settle()

    assert stored(jelly, "admin-credentials") == saved
    assert jelly.api.user == (saved["username"], saved["password"])
    assert len(jelly.api.keys) == 1
    assert report.blocked == report.waiting == ()


def test_a_wizard_a_person_completed_blocks_and_changes_nothing(jelly: Jellyfin) -> None:
    jelly.api.completed = True
    jelly.relate("media-manager", "radarr", manager("radarr", "radarr", "/movies"))

    report = jelly.settle()

    assert list(report.blocked) == ["Jellyfin was set up outside the charm"]
    assert not jelly.fakes.secrets.stored
    assert jelly.api.libraries == [] and jelly.api.keys == {}


def test_a_key_made_earlier_is_taken_not_duplicated(jelly: Jellyfin) -> None:
    jelly.api.keys["earlier"] = "charmarr"

    jelly.settle()

    assert stored(jelly, "api-key") == {"api-key": "earlier"}
    assert jelly.api.keys == {"earlier": "charmarr"}


def test_a_second_run_writes_nothing(jelly: Jellyfin) -> None:
    jelly.settle()
    writes, calls = jelly.fakes.writes, jelly.fakes.http.writes

    jelly.run()

    assert (jelly.fakes.writes, jelly.fakes.http.writes) == (writes, calls)


# --- the key


def test_rotation_uses_the_old_key_and_revokes_it(jelly: Jellyfin) -> None:
    jelly.settle()
    old = stored(jelly, "api-key")["api-key"]
    jelly.api.user = (jelly.api.user[0], "changed in the UI")  # type: ignore[index]
    jelly.api.sessions.clear()

    jelly.run(rotate=["api-key"])

    new = stored(jelly, "api-key")["api-key"]
    assert new != old
    assert jelly.api.keys == {new: "charmarr"}
    assert old in jelly.api.tokens


# --- libraries


def test_libraries_are_made_once_per_folder(jelly: Jellyfin) -> None:
    jelly.relate("media-manager", "radarr", manager("radarr", "radarr", "/movies"))
    jelly.relate("media-manager", "sonarr", manager("sonarr", "sonarr", "/tv"))
    jelly.api.libraries.append(("Mine", "tvshows", "/tv"))

    jelly.settle()
    jelly.settle()

    assert jelly.api.libraries == [("Mine", "tvshows", "/tv"), ("Movies", "movies", "/movies")]


# --- system.xml


def test_the_metrics_endpoint_is_on_and_the_service_follows_it(jelly: Jellyfin) -> None:
    jelly.settle()

    assert config.metrics_enabled(jelly.fakes.files.read("jellyfin", SYSTEM_XML))
    assert jelly.fakes.files.owners["jellyfin", SYSTEM_XML] == (1000, 1000)


def test_system_xml_is_handed_to_the_app_user() -> None:
    files = FakeFiles()
    files.write("jellyfin", SYSTEM_XML, SEEDED, uid=0, gid=0, mode=0o644)

    assert system_xml(EFFECT, files)

    assert files.owners["jellyfin", SYSTEM_XML] == (1234, 5678)


def test_nothing_is_written_when_metrics_are_on_or_the_file_is_not_there_yet() -> None:
    files = FakeFiles()
    assert not system_xml(EFFECT, files)

    files.write("jellyfin", SYSTEM_XML, SEEDED.replace("false", "true"), uid=1, gid=1, mode=0o644)
    writes = files.writes

    assert not system_xml(EFFECT, files)
    assert files.writes == writes


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("<EnableMetrics>false</EnableMetrics>", "<EnableMetrics>true</EnableMetrics>"),
        ("<EnableMetrics>\n true </EnableMetrics>", "<EnableMetrics>true</EnableMetrics>"),
        (
            '<ServerConfiguration a="b"><X/></ServerConfiguration>',
            '<ServerConfiguration a="b">\n  <EnableMetrics>true</EnableMetrics><X/></ServerConfiguration>',
        ),
    ],
)
def test_enabling_metrics(content: str, expected: str) -> None:
    assert config.enable_metrics(content) == expected


# --- when it cannot proceed


def test_a_login_jellyfin_refuses_needs_a_person(jelly: Jellyfin) -> None:
    jelly.api.fail_on = "/Startup/Complete"
    jelly.settle()
    jelly.api.fail_on = None
    jelly.api.completed = True
    jelly.api.user = ("someone", "theirs")

    report = jelly.run()

    assert [b for b in report.blocked if "refused the admin login" in b]
    assert "api-key" not in jelly.fakes.secrets.stored


def test_nothing_is_asked_of_jellyfin_while_it_does_not_answer(jelly: Jellyfin) -> None:
    jelly.settle()
    jelly.api.down = True
    writes = jelly.fakes.http.writes

    report = jelly.run()

    assert "Waiting for workload" in report.waiting
    assert jelly.fakes.http.writes == writes
