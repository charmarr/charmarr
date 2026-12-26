#!/usr/bin/env python3
# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Radarr, the movie collection manager, as a Juju charm.

The charm is a recipe: a list of genes. Each gene is one feature, such as
"run the app", "mount the shared media storage" or "register the download
clients". On every hook, ArrNA asks each gene what it wants, compares that with
what is there, and changes only the difference.

The genes live in `genes/` at the root of the repository, and Sonarr uses the
same ones. This file only says which genes Radarr is made of, and what is
particular to Radarr: its port, its command, its folders and its profiles.
"""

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
from genes.root_folder.facts import Variant

# What makes this *arr app Radarr. Sonarr passes its own values to the same genes.
RADARR = Arr(
    name="radarr",
    container="radarr",
    port=7878,
    # Started directly, without the image's s6 init.
    command="/app/radarr/bin/Radarr -nobrowser -data=/config",
)

# Where movies go in the shared storage, chosen by the `variant` option.
MOVIE_FOLDERS: dict[Variant, str] = {
    "standard": "/data/media/movies",
    "4k": "/data/media/movies-uhd",
    "anime": "/data/media/anime/movies",
}

# The TRaSH guide profiles Recyclarr syncs for each variant, unless the
# `trash-profiles` option names others. The standard variant syncs none.
TRASH_PROFILES: dict[Variant, str] = {
    "4k": "uhd-bluray-web",
    "anime": "anime-remux-1080p",
}

RECIPE = (
    # What every Charmarr charm has: logs to Loki, traces of the charm itself,
    # and a Velero backup of the app's volumes.
    platform.GENE,
    # The web UI behind Traefik. Radarr's URL base follows the ingress path.
    ingress.gene(port=RADARR.port),
    # Mounts the media volume from charmarr-storage, and runs Radarr as the
    # user that owns it.
    storage_client.gene(containers=(RADARR.container,)),
    # Optional. Sends the pod's traffic through the gluetun VPN gateway, and
    # waits while the VPN is down.
    vpn_client.GENE,
    # Radarr itself: the API key in a Juju secret, config.xml, the service,
    # and a restart when the key, URL base or log level changes.
    arr_app.gene(RADARR),
    # Tells Kubernetes when Radarr answers. Runs on every unit, though only
    # the leader runs Radarr.
    arr_app.readiness(RADARR),
    # Keeps Radarr's download clients in line with the download-client
    # relations: adds, updates and removes them. Downloads are filed under
    # the app's name.
    download_clients.gene(manager="radarr", category_field="movieCategory"),
    # Creates the movie folder for the variant and adds it to Radarr. Folders
    # added by hand stay.
    root_folder.gene(container=RADARR.container, folders=MOVIE_FOLDERS),
    # Syncs quality profiles with Recyclarr once a day, or when the
    # sync-trash-profiles action asks.
    recyclarr.gene(container="recyclarr", defaults=TRASH_PROFILES),
    # Tells request managers such as Seerr how to reach Radarr: URL, API key,
    # quality profiles and root folder.
    media_manager.gene(manager="radarr", port=RADARR.port, api_key=arr_app.API_KEY),
    # Tells Prowlarr how to reach Radarr, so Prowlarr can add its indexers.
    indexer_client.gene(manager="radarr", port=RADARR.port, api_key=arr_app.API_KEY),
    # Metrics: the scraparr exporter, the download queue, alert rules and
    # the Grafana dashboard.
    arr_exporter.gene(container="scraparr", prefix="RADARR", app_port=RADARR.port),
    # Reports which of these relations are bound. The charm's own topology alerts fire
    # when a required one is missing.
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


# ArrNA turns the recipe into an ops charm. charmcraft.yaml must declare the
# endpoints, options, actions, containers and storage the genes use, and a unit
# test checks that it does.
class RadarrCharm(charm_class(RECIPE)):
    """Radarr, built from RECIPE."""


if __name__ == "__main__":
    express(RadarrCharm)
