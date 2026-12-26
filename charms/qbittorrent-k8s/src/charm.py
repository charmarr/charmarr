#!/usr/bin/env python3
# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""qBittorrent, the torrent download client, as a Juju charm.

The charm is a recipe: a list of genes. Each gene is one feature, such as "run the app",
"mount the shared media storage" or "route traffic through the VPN". On every hook, ArrNA asks
each gene what it wants, compares that with what is there, and changes only the difference.

The genes live in `genes/` at the root of the repository. This file only says which genes
qBittorrent is made of. What is particular to qBittorrent is in `genes/qbittorrent`.
"""

from arrna.juju import charm_class, express
from genes import ingress, platform, qbittorrent, storage_client, topology, vpn_client
from genes.qbittorrent import facts

RECIPE = (
    # What every Charmarr charm has: logs to Loki, traces of the charm itself, and a Velero
    # backup of the app's volumes.
    platform.GENE,
    # The web UI behind Traefik. qBittorrent serves at its root, so the ingress removes its
    # path before the request arrives.
    ingress.gene(port=facts.PORT, strip_prefix=True),
    # Mounts the media volume from charmarr-storage, and runs qBittorrent as the user that
    # owns it.
    storage_client.gene(containers=(facts.CONTAINER,)),
    # Sends the pod's traffic through the gluetun VPN gateway, with a firewall that lets
    # nothing out but through the tunnel. Without a gateway the charm blocks, unless the
    # `unsafe-mode` option is on. qBittorrent depends on the same decision, so it never runs
    # without a VPN by chance, and removing the relation leaves the firewall in place.
    vpn_client.gene(kill_switch=True, required=True),
    # qBittorrent itself: its login in a Juju secret, qBittorrent.conf, the service, the
    # preferences and one category per media manager, and the exporter. Publishes the login
    # to the media managers.
    qbittorrent.GENE,
    # Tells Kubernetes when qBittorrent answers. Runs on every unit, though only the leader
    # runs qBittorrent.
    qbittorrent.READINESS,
    # Reports whether `unsafe-mode` is on, for the alert on downloads outside the VPN.
    vpn_client.UNSAFE_MODE_GAUGE,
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


# ArrNA turns the recipe into an ops charm. charmcraft.yaml must declare the endpoints,
# options, actions, containers and storage the genes use, and a unit test checks that it does.
class QBittorrentCharm(charm_class(RECIPE)):
    """qBittorrent, built from RECIPE."""


if __name__ == "__main__":
    express(QBittorrentCharm)
