#!/usr/bin/env python3
# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Sonarr, the TV series collection manager, as a Juju charm.

The charm is a recipe: a list of genes. Each gene is one feature, such as
"run the app", "mount the shared media storage" or "register the download
clients". On every hook, ArrNA asks each gene what it wants, compares that with
what is there, and changes only the difference.

The genes live in `genes/` at the root of the repository, and Radarr uses the
same ones. This file only says which genes Sonarr is made of, and what is
particular to Sonarr: its port, its command, its folders and its profiles.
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

# What makes this *arr app Sonarr. Radarr passes its own values to the same genes.
SONARR = Arr(
    name="sonarr",
    container="sonarr",
    port=8989,
    # Started directly, without the image's s6 init.
    command="/app/sonarr/bin/Sonarr -nobrowser -data=/config",
)

# Where series go in the shared storage, chosen by the `variant` option.
SERIES_FOLDERS: dict[Variant, str] = {
    "standard": "/data/media/tv",
    "4k": "/data/media/tv-uhd",
    "anime": "/data/media/anime/tv",
}

# The TRaSH guide profiles Recyclarr syncs for each variant, unless the
# `trash-profiles` option names others. The standard variant syncs none.
TRASH_PROFILES: dict[Variant, str] = {
    "4k": "web-2160p",
    "anime": "anime-remux-1080p",
}

RECIPE = (
    # What every Charmarr charm has: logs to Loki, traces of the charm itself,
    # and a Velero backup of the app's volumes.
    platform.GENE,
    # The web UI behind Traefik. Sonarr's URL base follows the ingress path.
    ingress.gene(port=SONARR.port),
    # Mounts the media volume from charmarr-storage, and runs Sonarr as the
    # user that owns it.
    storage_client.gene(containers=(SONARR.container,)),
    # Optional. Sends the pod's traffic through the gluetun VPN gateway, and
    # waits while the VPN is down.
    vpn_client.GENE,
    # Sonarr itself: the API key in a Juju secret, config.xml, the service,
    # and a restart when the key, URL base or log level changes.
    arr_app.gene(SONARR),
    # Tells Kubernetes when Sonarr answers. Runs on every unit, though only
    # the leader runs Sonarr.
    arr_app.readiness(SONARR),
    # Keeps Sonarr's download clients in line with the download-client
    # relations: adds, updates and removes them. Downloads are filed under
    # the app's name.
    download_clients.gene(manager="sonarr", category_field="tvCategory"),
    # Creates the series folder for the variant and adds it to Sonarr. Folders
    # added by hand stay.
    root_folder.gene(container=SONARR.container, folders=SERIES_FOLDERS),
    # Syncs quality profiles with Recyclarr once a day, or when the
    # sync-trash-profiles action asks.
    recyclarr.gene(container="recyclarr", defaults=TRASH_PROFILES),
    # Tells request managers such as Seerr how to reach Sonarr: URL, API key,
    # quality profiles and root folder.
    media_manager.gene(manager="sonarr", port=SONARR.port, api_key=arr_app.API_KEY),
    # Tells Prowlarr how to reach Sonarr, so Prowlarr can add its indexers.
    indexer_client.gene(manager="sonarr", port=SONARR.port, api_key=arr_app.API_KEY),
    # Metrics: the scraparr exporter, the download queue, alert rules and
    # the Grafana dashboard.
    arr_exporter.gene(container="scraparr", prefix="SONARR", app_port=SONARR.port),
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
class SonarrCharm(charm_class(RECIPE)):
    """Sonarr, built from RECIPE."""


if __name__ == "__main__":
    express(SonarrCharm)
