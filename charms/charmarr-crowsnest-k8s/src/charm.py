#!/usr/bin/env python3
# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Charmarr Crowsnest: the fleet view of the whole Charmarr stack, as a Juju charm.

Every other Charmarr charm reports which of its relations are bound, and tells Crowsnest where.
Crowsnest joins that into a relation graph for Grafana, ships the dashboard that reads the same
metrics, and hands the SLO catalogue to sloth. The alerts on those metrics ship from the charm
that emits them.

It has no workload container. The graph is served by a small process next to the charm.

The charm is a recipe: a list of genes. Each gene is one feature. On every hook, ArrNA asks each
gene what it wants, compares that with what is there, and changes only the difference. The genes
live in `genes/` at the root of the repository.
"""

from arrna.juju import charm_class, express
from genes import crowsnest, ingress, platform

RECIPE = (
    # Logs to Loki and traces of the charm itself. There is nothing to back up.
    platform.gene(backup_claims=False),
    # Where the graph is reachable from outside. Grafana's datasource follows it. The ingress
    # removes its path before the request reaches the graph server, which serves at its root.
    ingress.gene(port=crowsnest.GRAPH_PORT, strip_prefix=True),
    # Polls the topology of every related charm, serves the graph on each unit, and reports
    # Crowsnest's own relations like every other charm does.
    crowsnest.FLEET,
    # The SLO catalogue for sloth, from the leader.
    crowsnest.SLOS,
    # The scrape target, the fleet dashboard, and the datasource for the graph.
    crowsnest.OFFERS,
)


# ArrNA turns the recipe into an ops charm. charmcraft.yaml must declare the endpoints the
# genes use, and a unit test checks that it does.
class CharmarrCrowsnestCharm(charm_class(RECIPE)):
    """Charmarr Crowsnest, built from RECIPE."""


if __name__ == "__main__":
    express(CharmarrCrowsnestCharm)
