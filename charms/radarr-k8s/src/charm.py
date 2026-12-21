#!/usr/bin/env python3
# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Radarr, the movie collection manager, as a list of genes."""

from arrna.juju import charm_class, express
from genes import (
    arr_app,
    arr_exporter,
    download_clients,
    indexer_client,
    ingress,
    media_manager,
    platform,
    recyclarr,
    root_folder,
    storage_client,
    topology,
    vpn_client,
)
from genes.arr_app.facts import Arr

RADARR = Arr(
    name="radarr",
    container="radarr",
    port=7878,
    # Started directly, without the image's s6 init.
    command="/app/radarr/bin/Radarr -nobrowser -data=/config",
)

RECIPE = (
    platform.GENE,
    ingress.gene(port=RADARR.port),
    storage_client.gene(containers=(RADARR.container,)),
    vpn_client.GENE,
    arr_app.gene(RADARR),
    arr_app.readiness(RADARR),
    download_clients.gene(manager="radarr", category_field="movieCategory"),
    root_folder.gene(
        container=RADARR.container,
        folders={
            "standard": "/data/media/movies",
            "4k": "/data/media/movies-uhd",
            "anime": "/data/media/anime/movies",
        },
    ),
    recyclarr.gene(
        container="recyclarr",
        defaults={"4k": "uhd-bluray-web", "anime": "anime-remux-1080p"},
    ),
    media_manager.gene(manager="radarr", port=RADARR.port, api_key=arr_app.API_KEY),
    indexer_client.gene(manager="radarr", port=RADARR.port, api_key=arr_app.API_KEY),
    arr_exporter.gene(container="scraparr", prefix="RADARR", app_port=RADARR.port),
    topology.gene(
        (
            topology.Relation(name="download-client", role="requires", required=True),
            topology.Relation(name="media-indexer", role="requires", required=True),
            topology.Relation(name="media-storage", role="requires", required=True),
            topology.Relation(name="vpn-gateway", role="requires"),
            topology.Relation(name="media-manager", role="provides"),
        )
    ),
)


class RadarrCharm(charm_class(RECIPE)):
    """Built from RECIPE."""


if __name__ == "__main__":
    express(RadarrCharm)
