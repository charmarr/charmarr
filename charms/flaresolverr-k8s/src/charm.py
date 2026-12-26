#!/usr/bin/env python3
# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""FlareSolverr, the Cloudflare bypass proxy for Prowlarr, as a Juju charm.

The charm is a recipe: a list of genes. Each gene is one feature, such as "run the app" or
"tell Prowlarr where it is". On every hook, ArrNA asks each gene what it wants, compares that
with what is there, and changes only the difference.

The genes live in `genes/` at the root of the repository. This file only says which genes
FlareSolverr is made of. What is particular to FlareSolverr is in `genes/flaresolverr`.
"""

from arrna.juju import charm_class, express
from genes import flaresolverr, platform, topology

RECIPE = (
    # What every Charmarr charm has: logs to Loki and traces of the charm itself. There is no
    # volume to back up.
    platform.gene(backup_claims=False),
    # FlareSolverr itself: the service, native metrics, and its URL for Prowlarr.
    flaresolverr.GENE,
    # Tells Kubernetes when FlareSolverr answers. Runs on every unit, though only the leader
    # publishes.
    flaresolverr.READINESS,
    # Reports which of these relations are bound, for crowsnest.
    topology.gene((topology.Relation(name="flaresolverr", role="provides"),)),
)


# ArrNA turns the recipe into an ops charm. charmcraft.yaml must declare the endpoints,
# options, actions, containers and storage the genes use, and a unit test checks that it does.
class FlareSolverrCharm(charm_class(RECIPE)):
    """FlareSolverr, built from RECIPE."""


if __name__ == "__main__":
    express(FlareSolverrCharm)
