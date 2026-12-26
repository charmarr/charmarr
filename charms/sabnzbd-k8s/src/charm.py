#!/usr/bin/env python3
# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""SABnzbd, the Usenet download client, as a Juju charm.

The charm is a recipe: a list of genes. Each gene is one feature, such as
"run the app", "mount the shared media storage" or "keep the VPN's kill switch
in place". On every hook, ArrNA asks each gene what it wants, compares that
with what is there, and changes only the difference.

The genes live in `genes/` at the root of the repository. This file only says
which genes SABnzbd is made of.
"""

from arrna.juju import charm_class, express
from genes import (
    ingress,
    platform,
    sabnzbd,
    storage_client,
    topology,
    vpn_client,
)

RECIPE = (
    # What every Charmarr charm has: logs to Loki, traces of the charm itself,
    # and a Velero backup of the app's volumes.
    platform.GENE,
    # The web UI behind Traefik. SABnzbd's URL base follows the ingress path.
    ingress.gene(port=sabnzbd.PORT),
    # Mounts the media volume from charmarr-storage, and runs SABnzbd as the
    # user that owns it.
    storage_client.gene(containers=(sabnzbd.CONTAINER,)),
    # Sends the pod's traffic through the gluetun VPN gateway, with a firewall
    # that lets nothing out but through the tunnel. Without the relation the
    # charm is blocked, unless unsafe-mode is on. The service waits for the same
    # decision, so removing the relation never takes the firewall away while
    # SABnzbd keeps running.
    vpn_client.gene(kill_switch=True, required=True),
    # charmarr_unsafe_mode_enabled, for the alert on downloads outside the VPN.
    vpn_client.UNSAFE_MODE_GAUGE,
    # SABnzbd itself: the API key in a Juju secret, the keys of sabnzbd.ini the
    # charm owns, the service, the download folders, a category for each media
    # manager, and the download-client data the media managers read.
    sabnzbd.gene(),
    # Tells Kubernetes when SABnzbd answers. Runs on every unit, though only
    # the leader runs SABnzbd.
    sabnzbd.readiness(),
    # Metrics: the sabnzbd-exporter sidecar, the download queue, alert rules
    # and the Grafana dashboard.
    sabnzbd.exporter(),
    # Reports which of these relations are bound. The charm's own topology alerts fire
    # when a required one is missing.
    topology.gene(
        (
            topology.Relation(name="media-storage", role="requires", required=True),
            topology.Relation(name="vpn-gateway", role="requires"),
            topology.Relation(name="download-client", role="provides"),
        )
    ),
)


# ArrNA turns the recipe into an ops charm. charmcraft.yaml must declare the
# endpoints, options, actions, containers and storage the genes use, and a unit
# test checks that it does.
class SabnzbdCharm(charm_class(RECIPE)):
    """SABnzbd, built from RECIPE."""


if __name__ == "__main__":
    express(SabnzbdCharm)
