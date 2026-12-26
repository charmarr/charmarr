#!/usr/bin/env python3
# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Charmarr Storage: the shared media volume, as a Juju charm.

Every Charmarr app mounts the same claim, so a download can be hardlinked into
the library instead of copied. This charm creates that claim, checks that the
media user can write to it, and tells the apps its name and that user.

It has no workload container: it only manages Kubernetes objects.

The charm is a recipe: a list of genes. Each gene is one feature. On every
hook, ArrNA asks each gene what it wants, compares that with what is there, and
changes only the difference. The genes live in `genes/` at the root of the
repository.
"""

from arrna.juju import charm_class, express
from genes import platform, shared_storage, topology

RECIPE = (
    # Logs to Loki and traces of the charm itself. No backups: the media is
    # the user's own, and far too big for Velero.
    platform.gene(backup_claims=False),
    # The claim, and for NFS or a host path the volume under it. Chosen by
    # `backend-type`, which cannot change once the claim exists. A bigger
    # `size` grows the claim. Nothing is ever recreated, and the media is only
    # deleted on removal of the app with `cleanup-on-remove`.
    shared_storage.VOLUME,
    # A short Job writes a file on the claim as `puid` and `pgid`, again about
    # every 5 minutes, so broken permissions show up even long after deploy.
    # The last result stands while the next check runs.
    shared_storage.PERMISSION_CHECK,
    # Tells the apps on media-storage the claim, its mount path and the user,
    # once that user can write to it. Takes it back when it no longer can.
    shared_storage.PROVIDER,
    # Metrics: consumers, whether the claim is bound, its size, and the last
    # permission check. With alert rules and a Grafana dashboard.
    shared_storage.GAUGES,
    # Reports whether media-storage is bound. The charm's own topology alert fires
    # when nothing uses it.
    topology.gene((topology.Relation(name="media-storage", role="provides"),)),
)


# ArrNA turns the recipe into an ops charm. charmcraft.yaml must declare the
# endpoints and options the genes use, and a unit test checks that it does.
class CharmarrStorageCharm(charm_class(RECIPE)):
    """Charmarr Storage, built from RECIPE."""


if __name__ == "__main__":
    express(CharmarrStorageCharm)
