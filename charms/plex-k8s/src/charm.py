#!/usr/bin/env python3
# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Plex Media Server as a Juju charm.

The charm is a recipe: a list of genes. Each gene is one feature, such as "run the
app", "mount the shared media storage" or "create a library for each media manager".
On every hook, ArrNA asks each gene what it wants, compares that with what is there,
and changes only the difference.

The genes live in `genes/` at the root of the repository. This file only says which
genes Plex is made of.
"""

import ops
from arrna import EffectFailed
from arrna.juju import charm_class, express
from arrna.juju.ports import PebbleFiles, RealHttp
from genes import ingress, media_server, platform, plex, storage_client, topology
from genes.plex.facts import CONTAINER, PREFERENCES
from pydantic import SecretStr

RECIPE = (
    # What every Charmarr charm has: logs to Loki, traces of the charm itself,
    # and a Velero backup of the app's volumes.
    platform.GENE,
    # The web UI behind Traefik. Plex has no URL base, so the ingress strips its path.
    ingress.gene(port=plex.PORT, strip_prefix=True),
    # Mounts the media volume from charmarr-storage, and runs Plex as the user that owns it.
    storage_client.gene(containers=(plex.CONTAINER,)),
    # The node's GPU at /dev/dri, when the hardware-transcoding option is on.
    media_server.transcoding(containers=(plex.CONTAINER,)),
    # Plex itself: the folders it needs, the service, the claim with the claim-token
    # option, and how request managers reach it on media-server.
    plex.gene(),
    # Tells Kubernetes when Plex answers. Runs on every unit, though only the
    # leader runs Plex.
    plex.readiness(),
    # One library for each root folder of the related media managers.
    media_server.LIBRARIES,
    plex.libraries(),
    # Metrics: the plex-exporter sidecar, alert rules and the Grafana dashboard.
    plex.exporter(),
    # Reports which of these relations are bound. The charm's own topology alerts fire
    # when a required one is missing.
    topology.gene(
        (
            topology.Relation(name="media-storage", role="requires", required=True),
            topology.Relation(name="media-manager", role="requires"),
            topology.Relation(name="media-server", role="provides"),
        )
    ),
)


def force_reclaim(charm: ops.CharmBase, event: ops.ActionEvent) -> None:
    """Link the server to another plex.tv account, replacing the current one."""
    token = str(event.params.get("claim-token", "")).strip()
    if not token:
        event.fail("claim-token parameter is required")
        return
    try:
        plex.claim_server(
            PebbleFiles(charm.unit),
            RealHttp(),
            SecretStr(token),
            container=CONTAINER,
            path=PREFERENCES,
            force=True,
        )
    except EffectFailed as e:
        event.fail(str(e))


ACTIONS = {"force-reclaim": force_reclaim}


# ArrNA turns the recipe into an ops charm. charmcraft.yaml must declare the
# endpoints, options, actions, containers and storage the genes use, and a unit
# test checks that it does.
class PlexCharm(charm_class(RECIPE, actions=ACTIONS)):
    """Plex, built from RECIPE."""


if __name__ == "__main__":
    express(PlexCharm)
