#!/usr/bin/env python3
# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Jellyfin, the media server, as a Juju charm.

The charm is a recipe: a list of genes. Each gene is one feature, such as "run the app",
"mount the shared media storage" or "make libraries". On every hook, ArrNA asks each gene what
it wants, compares that with what is there, and changes only the difference.

The genes live in `genes/` at the root of the repository. This file only says which genes
Jellyfin is made of. What is particular to Jellyfin is in `genes/jellyfin`.
"""

from arrna.juju import charm_class, express
from genes import ingress, jellyfin, media_server, platform, storage_client, topology

RECIPE = (
    # What every Charmarr charm has: logs to Loki, traces of the charm itself, and a Velero
    # backup of the app's volumes.
    platform.GENE,
    # The web UI behind Traefik. Jellyfin serves at its root, so the ingress removes its path
    # before the request arrives.
    ingress.gene(port=jellyfin.PORT, strip_prefix=True),
    # Mounts the media volume from charmarr-storage, and runs Jellyfin as the user that owns
    # it.
    storage_client.gene(containers=(jellyfin.CONTAINER,)),
    # The node's GPU at /dev/dri, while the `hardware-transcoding` option is on.
    media_server.transcoding(containers=(jellyfin.CONTAINER,)),
    # One library per root folder of the related media managers.
    media_server.LIBRARIES,
    # Jellyfin itself: the startup wizard, the administrator's login and the API key in Juju
    # secrets, the service, native metrics, and the libraries. Tells request managers where it
    # is and how to log in.
    jellyfin.GENE,
    # Tells Kubernetes when Jellyfin answers. Runs on every unit, though only the leader runs
    # Jellyfin.
    jellyfin.READINESS,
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


# ArrNA turns the recipe into an ops charm. charmcraft.yaml must declare the endpoints,
# options, actions, containers and storage the genes use, and a unit test checks that it does.
class JellyfinCharm(charm_class(RECIPE)):
    """Jellyfin, built from RECIPE."""


if __name__ == "__main__":
    express(JellyfinCharm)
