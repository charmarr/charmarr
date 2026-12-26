#!/usr/bin/env python3
# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Seerr, the request manager, as a Juju charm.

The charm is a recipe: a list of genes. Each gene is one feature, such as "run the app",
"serve the web UI behind Traefik" or "connect the media managers". On every hook, ArrNA asks
each gene what it wants, compares that with what is there, and changes only the difference.

The genes live in `genes/` at the root of the repository. This file only says which genes
Seerr is made of. What is particular to Seerr is in `genes/seerr`.
"""

import ops
from arrna.juju import charm_class, express
from genes import arr_app, ingress, platform, seerr, topology

RECIPE = (
    # What every Charmarr charm has: logs to Loki, traces of the charm itself, and a Velero
    # backup of the app's volumes.
    platform.GENE,
    # The web UI behind Traefik. Seerr serves at its root, so the ingress removes its path
    # before the request arrives.
    ingress.gene(port=seerr.PORT, strip_prefix=True),
    # Seerr has no shared storage, so no storage charm tells it who to run as.
    arr_app.run_as(uid=seerr.UID, gid=seerr.GID),
    # Seerr itself: its API key in a Juju secret, the service, first-run setup against
    # Jellyfin, the Radarr and Sonarr servers, and request metrics. Tells the media managers
    # that it requests from them.
    seerr.GENE,
    # Tells Kubernetes when Seerr answers. Runs on every unit, though only the leader runs
    # Seerr.
    seerr.READINESS,
    # Reports which of these relations are bound. The charm's own topology alerts fire
    # when a required one is missing.
    topology.gene(
        (
            topology.Relation(name="media-manager", role="requires", required=True),
            topology.Relation(name="media-server", role="requires", required=True),
        )
    ),
)

STAGED = "/tmp/seerr-import.tgz"


def import_config(charm: ops.CharmBase, event: ops.ActionEvent) -> None:
    """Replace /app/config with an Overseerr export. This is a migration, so it never merges.

    Seerr migrates the Overseerr schema when it starts. The API key in the export is then
    replaced by the one Juju holds, as with any other change made behind the charm's back.
    """
    container = charm.unit.get_container(seerr.CONTAINER)
    if not charm.unit.is_leader():
        event.fail("This action can only run on the leader unit")
        return
    if not container.can_connect():
        event.fail("Cannot connect to Pebble")
        return
    path = str(event.params.get("path", "")).strip()
    expected = str(event.params.get("sha256", "")).strip()
    if not path:
        event.fail("path parameter is required")
        return
    try:
        container.list_files(path)
    except ops.pebble.Error:
        event.fail(f"Tarball not found at {path}")
        return
    if expected:
        try:
            out, _ = container.exec(["sha256sum", path]).wait_output()
        except ops.pebble.ExecError as e:
            event.fail(f"Failed to compute sha256: {e}")
            return
        if (actual := out.split()[0]) != expected:
            event.fail(f"sha256 mismatch: expected {expected}, got {actual}")
            return

    config = seerr.CONFIG
    services = container.get_services(seerr.SERVICE)
    if services and services[seerr.SERVICE].is_running():
        container.stop(seerr.SERVICE)
    # Out of the folder first, or the wipe would delete what is about to be extracted.
    try:
        container.exec(["mv", path, STAGED]).wait_output()
        container.exec(["sh", "-c", f"rm -rf {config}/* {config}/.[!.]*"]).wait()
        container.exec(["tar", "-xzf", STAGED, "-C", config]).wait_output()
        container.exec(["rm", "-f", STAGED]).wait()
    except ops.pebble.ExecError as e:
        event.fail(f"Failed to extract tarball: {e}")
        return
    container.exec(["chown", "-R", f"{seerr.UID}:{seerr.GID}", config]).wait()
    container.replan()
    event.set_results({"result": f"Config imported from {path}; Seerr will migrate it on start"})


ACTIONS = {"import-config": import_config}


# ArrNA turns the recipe into an ops charm. charmcraft.yaml must declare the endpoints,
# options, actions, containers and storage the genes use, and a unit test checks that it does.
class SeerrCharm(charm_class(RECIPE, actions=ACTIONS)):
    """Seerr, built from RECIPE."""


if __name__ == "__main__":
    express(SeerrCharm)
