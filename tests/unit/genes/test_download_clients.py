# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from typing import Any

from radarr_like import Radarr

TORRENT = {
    "api_url": "http://qbittorrent.media.svc.cluster.local:8080",
    "credentials_secret_id": "secret:qb",
    "client": "qbittorrent",
    "client_type": "torrent",
    "instance_name": "qbittorrent",
}
USENET = {
    "api_url": "https://sabnzbd:8443",
    "api_key_secret_id": "secret:sab",
    "client": "sabnzbd",
    "client_type": "usenet",
    "instance_name": "sabnzbd",
    "base_path": "/sab",
}
SECRETS = {"secret:qb": {"username": "admin", "password": "pw"}, "secret:sab": {"api-key": "k"}}


def fields(radarr: Radarr) -> dict[str, dict[str, Any]]:
    return {
        client["name"]: {field["name"]: field["value"] for field in client["fields"]}
        for client in radarr.arr.clients.values()
    }


def with_clients(radarr: Radarr, *clients: dict[str, Any]) -> Radarr:
    for client in clients:
        radarr.relate("download-client", client["instance_name"], client, SECRETS)
    radarr.settle()
    return radarr


def test_related_clients_are_added(radarr: Radarr) -> None:
    with_clients(radarr, TORRENT, USENET)

    assert fields(radarr) == {
        "qbittorrent": {
            "host": "qbittorrent.media.svc.cluster.local",
            "port": 8080,
            "useSsl": False,
            "urlBase": "",
            "username": "admin",
            "password": "pw",
            "movieCategory": "radarr",
        },
        "sabnzbd": {
            "host": "sabnzbd",
            "port": 8443,
            "useSsl": True,
            "urlBase": "/sab",
            "apiKey": "k",
            "movieCategory": "radarr",
        },
    }
    assert radarr.fakes.relations.published["download-client"] == {
        "manager": "radarr",
        "instance_name": "radarr",
    }


def test_changed_client_is_updated_once(radarr: Radarr) -> None:
    with_clients(radarr, TORRENT)

    with_clients(radarr, {**TORRENT, "api_url": "http://qbittorrent:9090"})
    writes = radarr.fakes.http.writes
    radarr.run()

    assert fields(radarr)["qbittorrent"]["port"] == 9090
    assert radarr.fakes.http.writes == writes


def test_rotated_secret_is_written_although_the_app_masks_it(radarr: Radarr) -> None:
    with_clients(radarr, TORRENT)
    writes = radarr.fakes.http.writes

    radarr.relate(
        "download-client",
        "qbittorrent",
        TORRENT,
        {"secret:qb": {"username": "admin", "password": "new"}},
    )
    radarr.settle()
    assert fields(radarr)["qbittorrent"]["password"] == "new"
    assert radarr.fakes.http.writes == writes + 1

    radarr.run()
    assert radarr.fakes.http.writes == writes + 1


def test_removing_the_last_client_removes_it(radarr: Radarr) -> None:
    with_clients(radarr, TORRENT)

    radarr.unrelate("download-client", "qbittorrent")
    radarr.settle()

    assert radarr.arr.clients == {}


def test_client_with_unreadable_data_is_not_removed(radarr: Radarr) -> None:
    with_clients(radarr, TORRENT, USENET)

    radarr.relate("download-client", "sabnzbd", "{not json")
    radarr.unrelate("download-client", "qbittorrent")
    radarr.settle()

    assert set(fields(radarr)) == {"qbittorrent", "sabnzbd"}


def test_client_switched_off_in_the_app_is_switched_back_on(radarr: Radarr) -> None:
    with_clients(radarr, TORRENT)
    for client in radarr.arr.clients.values():
        client["enable"] = False

    radarr.run()

    assert all(client["enable"] for client in radarr.arr.clients.values())


def test_client_with_two_ways_to_log_in_is_ignored(radarr: Radarr) -> None:
    with_clients(radarr, {**TORRENT, "api_key_secret_id": "secret:sab"})

    assert radarr.arr.clients == {}


def test_a_duplicate_of_a_client_is_removed_keeping_the_oldest(radarr: Radarr) -> None:
    with_clients(radarr, TORRENT, USENET)
    (oldest,) = (n for n, c in radarr.arr.clients.items() if c["name"] == "qbittorrent")
    radarr.arr.clients[100] = {**radarr.arr.clients[oldest], "id": 100}

    radarr.settle()

    assert sorted(c["name"] for c in radarr.arr.clients.values()) == ["qbittorrent", "sabnzbd"]
    assert oldest in radarr.arr.clients


def test_a_post_saved_after_it_timed_out_leaves_one_client(radarr: Radarr) -> None:
    radarr.arr.timed_out_posts = 1

    with_clients(radarr, TORRENT)

    assert radarr.arr.timed_out_posts == 0
    assert [c["name"] for c in radarr.arr.clients.values()] == ["qbittorrent"]
    assert fields(radarr)["qbittorrent"]["password"] == "pw"
