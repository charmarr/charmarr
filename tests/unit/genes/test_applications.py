# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from typing import Any

from prowlarr_like import Prowlarr

from genes.applications.facts import ApplicationsSettings

RADARR = {
    "api_url": "http://radarr.media.svc.cluster.local:7878",
    "api_key_secret_id": "secret:radarr",
    "manager": "radarr",
    "instance_name": "radarr",
    "base_path": "/radarr",
}
SONARR = {
    "api_url": "http://sonarr:8989/",
    "api_key_secret_id": "secret:sonarr",
    "manager": "sonarr",
    "instance_name": "sonarr",
}
SECRETS = {"secret:radarr": {"api-key": "rk"}, "secret:sonarr": {"api-key": "sk"}}
URL = "http://prowlarr.media.svc.cluster.local:9696"


def fields(prowlarr: Prowlarr) -> dict[str, dict[str, Any]]:
    return {
        a["name"]: {f["name"]: f["value"] for f in a["fields"]}
        for a in prowlarr.api.applications.values()
    }


def with_managers(prowlarr: Prowlarr, *managers: dict[str, Any]) -> Prowlarr:
    for manager in managers:
        prowlarr.relate("media-indexer", manager["instance_name"], manager, SECRETS)
    prowlarr.settle()
    return prowlarr


def test_related_managers_are_added_as_applications(prowlarr: Prowlarr) -> None:
    with_managers(prowlarr, RADARR, SONARR)

    assert fields(prowlarr) == {
        "radarr": {
            "prowlarrUrl": URL,
            "baseUrl": "http://radarr.media.svc.cluster.local:7878/radarr",
            "apiKey": "rk",
            "syncCategories": [2000, 2010, 2020, 2030, 2040, 2045, 2050, 2060, 2070, 2080, 2090],
        },
        "sonarr": {
            "prowlarrUrl": URL,
            "baseUrl": "http://sonarr:8989",
            "apiKey": "sk",
            "syncCategories": [5000, 5010, 5020, 5030, 5040, 5045, 5050, 5060, 5070, 5080, 5090],
        },
    }
    radarr = next(a for a in prowlarr.api.applications.values() if a["name"] == "radarr")
    assert (radarr["implementation"], radarr["configContract"]) == ("Radarr", "RadarrSettings")
    assert radarr["syncLevel"] == "fullSync"


def test_managers_learn_where_prowlarr_is(prowlarr: Prowlarr) -> None:
    prowlarr.settle()

    assert prowlarr.fakes.relations.published["media-indexer"] == {
        "api_url": URL,
        "api_key_secret_id": "secret:api-key",
        "indexer": "prowlarr",
        "base_path": "/prowlarr",
    }
    assert ("media-indexer", "api-key") in prowlarr.fakes.relations.shared


def test_a_second_run_writes_nothing_although_prowlarr_masks_keys(prowlarr: Prowlarr) -> None:
    with_managers(prowlarr, RADARR, SONARR)
    writes = prowlarr.fakes.http.writes

    prowlarr.run()

    assert prowlarr.fakes.http.writes == writes


def test_a_changed_manager_is_updated_once(prowlarr: Prowlarr) -> None:
    with_managers(prowlarr, RADARR)

    with_managers(prowlarr, {**RADARR, "base_path": "/movies"})
    writes = prowlarr.fakes.http.writes
    prowlarr.run()

    assert fields(prowlarr)["radarr"]["baseUrl"].endswith(":7878/movies")
    assert prowlarr.fakes.http.writes == writes


def test_a_rotated_key_is_written_although_prowlarr_masks_it(prowlarr: Prowlarr) -> None:
    with_managers(prowlarr, RADARR)
    prowlarr.relate("media-indexer", "radarr", RADARR, {"secret:radarr": {"api-key": "new"}})

    prowlarr.settle()

    assert fields(prowlarr)["radarr"]["apiKey"] == "new"


def test_removing_the_last_manager_removes_its_application(prowlarr: Prowlarr) -> None:
    with_managers(prowlarr, RADARR)

    prowlarr.unrelate("media-indexer", "radarr")
    prowlarr.settle()

    assert prowlarr.api.applications == {}


def test_a_manager_with_unreadable_data_is_not_removed(prowlarr: Prowlarr) -> None:
    with_managers(prowlarr, RADARR, SONARR)

    prowlarr.relate("media-indexer", "sonarr", "{not json")
    prowlarr.unrelate("media-indexer", "radarr")
    prowlarr.settle()

    assert set(fields(prowlarr)) == {"radarr", "sonarr"}


def test_a_manager_of_an_unknown_kind_is_ignored(prowlarr: Prowlarr) -> None:
    with_managers(prowlarr, {**RADARR, "manager": "bazarr"})

    assert prowlarr.api.applications == {}


def test_indexers_are_pushed_again_for_a_new_key_only(prowlarr: Prowlarr) -> None:
    with_managers(prowlarr, RADARR)
    assert prowlarr.api.commands == [{"name": "ApplicationIndexerSync", "forceSync": True}]

    prowlarr.run()
    assert prowlarr.api.forced_syncs == 1

    prowlarr.run(rotate=["api-key"])
    prowlarr.settle()
    assert prowlarr.api.forced_syncs == 2


def test_the_sync_action_pushes_indexers_again(prowlarr: Prowlarr) -> None:
    with_managers(prowlarr, RADARR)

    prowlarr.run(rerun=["indexer-sync"])

    assert prowlarr.api.forced_syncs == 2


def test_the_push_is_not_done_if_the_applications_failed(prowlarr: Prowlarr) -> None:
    with_managers(prowlarr, RADARR)
    syncs = prowlarr.api.forced_syncs

    prowlarr.api.broken.add(("PUT", "applications"))
    prowlarr.relate("media-indexer", "radarr", {**RADARR, "base_path": "/movies"}, SECRETS)
    prowlarr.run(rotate=["api-key"])
    report = prowlarr.run()

    assert report.failures
    assert prowlarr.api.forced_syncs == syncs

    prowlarr.api.broken.clear()
    prowlarr.settle()
    assert prowlarr.api.forced_syncs == syncs + 1
    assert fields(prowlarr)["radarr"]["baseUrl"].endswith(":7878/movies")


def test_sync_level_follows_the_option(prowlarr: Prowlarr) -> None:
    prowlarr.app.settings[ApplicationsSettings] = ApplicationsSettings(
        sync_level="add-remove-only"
    )

    with_managers(prowlarr, RADARR)
    assert [a["syncLevel"] for a in prowlarr.api.applications.values()] == ["addOnly"]

    prowlarr.app.settings[ApplicationsSettings] = ApplicationsSettings(sync_level="disabled")
    prowlarr.settle()
    assert [a["syncLevel"] for a in prowlarr.api.applications.values()] == ["disabled"]
