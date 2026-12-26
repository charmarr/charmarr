#!/usr/bin/env python3
# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Prowlarr, the indexer manager, as a Juju charm.

The charm is a recipe: a list of genes. Each gene is one feature, such as
"run the app", "connect the media managers" or "expose metrics". On every hook,
ArrNA asks each gene what it wants, compares that with what is there, and
changes only the difference.

The genes live in `genes/` at the root of the repository, and Radarr and Sonarr
use most of the same ones. This file only says which genes Prowlarr is made of,
and what is particular to Prowlarr: its port, its command and its user.
"""

from arrna.juju import charm_class, express
from genes import (
    applications,
    arr_app,
    arr_exporter,
    flaresolverr_client,
    ingress,
    platform,
    topology,
    vpn_client,
)
from genes.arr_app.facts import Arr

# What makes this *arr app Prowlarr. Its API is v1, where Radarr's is v3.
PROWLARR = Arr(
    name="prowlarr",
    container="prowlarr",
    port=9696,
    # Started directly, without the image's s6 init.
    command="/app/prowlarr/bin/Prowlarr -nobrowser -data=/config",
    api_version="v1",
)

RECIPE = (
    # What every Charmarr charm has: logs to Loki, traces of the charm itself,
    # and a Velero backup of the app's volumes.
    platform.GENE,
    # The web UI behind Traefik. Prowlarr's URL base follows the ingress path.
    ingress.gene(port=PROWLARR.port),
    # Prowlarr has no shared storage, so no storage charm tells it who to run as.
    arr_app.run_as(uid=1000, gid=1000),
    # Optional. Sends the pod's traffic through the gluetun VPN gateway, and
    # waits while the VPN is down.
    vpn_client.GENE,
    # Prowlarr itself: the API key in a Juju secret, config.xml, the service,
    # and a restart when the key, URL base or log level changes.
    arr_app.gene(PROWLARR),
    # Tells Kubernetes when Prowlarr answers. Runs on every unit, though only
    # the leader runs Prowlarr.
    arr_app.readiness(PROWLARR),
    # Tells Radarr, Sonarr and the like how to reach Prowlarr, and connects
    # them in Prowlarr so it pushes its indexers to them. A new API key makes
    # it push them again, and so does the sync-indexers action.
    applications.gene(port=PROWLARR.port, api_key=arr_app.API_KEY),
    # Optional. FlareSolverr as an indexer proxy for Cloudflare bypass.
    flaresolverr_client.GENE,
    # Metrics: the scraparr exporter, alert rules and the Grafana dashboard.
    # Prowlarr downloads nothing, so there are no queue gauges.
    arr_exporter.gene(
        container="scraparr", prefix="PROWLARR", app_port=PROWLARR.port, queue=False
    ),
    # Reports which of these relations are bound. The charm's own topology alerts fire
    # when a required one is missing.
    topology.gene(
        (
            topology.Relation(name="flaresolverr", role="requires"),
            topology.Relation(name="vpn-gateway", role="requires"),
            topology.Relation(name="media-indexer", role="provides"),
        )
    ),
)


# ArrNA turns the recipe into an ops charm. charmcraft.yaml must declare the
# endpoints, options, actions, containers and storage the genes use, and a unit
# test checks that it does.
class ProwlarrCharm(charm_class(RECIPE)):
    """Prowlarr, built from RECIPE."""


if __name__ == "__main__":
    express(ProwlarrCharm)
