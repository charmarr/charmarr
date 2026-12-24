# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""A related media manager gets the login and a category of its own."""

import jubilant

from tests.integration.helpers import (
    QBITTORRENT,
    RADARR_DIR,
    STORAGE,
    built_charm,
    get,
    relation_data,
    resources,
    settle,
)

RADARR = "radarr"


def test_a_related_radarr_gets_the_download_client_data(juju: jubilant.Juju) -> None:
    # The Radarr built from this checkout, so that both sides of the relation are the new ones.
    juju.deploy(
        str(built_charm(RADARR_DIR)), app=RADARR, trust=True, resources=resources(RADARR_DIR)
    )
    juju.integrate(f"{RADARR}:media-storage", f"{STORAGE}:media-storage")
    juju.integrate(f"{RADARR}:download-client", f"{QBITTORRENT}:download-client")
    settle(juju)

    data = relation_data(juju, f"{RADARR}/0", "download-client", "config")
    assert data["api_url"].startswith(f"http://{QBITTORRENT}."), data
    assert data["api_url"].endswith(":8080"), data
    assert data["credentials_secret_id"], data
    assert (data["client"], data["client_type"]) == ("qbittorrent", "torrent"), data


def test_the_media_manager_has_a_category(juju: jubilant.Juju) -> None:
    categories = get(juju, "/torrents/categories")

    assert categories[RADARR]["savePath"] == "/data/torrents/movies", categories
