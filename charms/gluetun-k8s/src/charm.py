#!/usr/bin/env python3
# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Gluetun: a VPN gateway for other Charmarr apps, as a Juju charm.

Gluetun runs the WireGuard tunnel. pod-gateway, in the same pod, lets the apps
related on vpn-gateway send their traffic through this pod, over VXLAN.

The charm is a recipe: a list of genes. Each gene is one feature. On every
hook, ArrNA asks each gene what it wants, compares that with what is there, and
changes only the difference. The genes live in `genes/` at the root of the
repository.
"""

import ops
from arrna.juju import charm_class, express
from arrna.juju.ports import RealHttp
from genes import gluetun, platform, topology, vpn_gateway
from genes.gluetun.observe import check

from _speedtest import handle_speedtest

RECIPE = (
    # Logs to Loki and traces of the charm itself. No backups: gluetun keeps
    # nothing worth restoring.
    platform.gene(backup_claims=False),
    # Gluetun with the user's WireGuard key, in a privileged container. Its
    # firewall lets out only the tunnel, the cluster, and the API server. A
    # check through the tunnel, not gluetun's own status, says whether the
    # VPN is up, and a dead tunnel wakes the charm within seconds. Also its
    # exporter, alert rules and dashboard.
    gluetun.GENE,
    # Tells Kubernetes when gluetun is ready, on every unit, so clients are
    # never sent to a unit that does not run the VPN.
    gluetun.READINESS,
    # pod-gateway's VXLAN end, and DHCP and DNS for the clients. Tells the
    # clients on vpn-gateway how to route through this pod and whether the VPN
    # is up. Down is published too: clients wait while it is.
    vpn_gateway.GENE,
    # Reports whether vpn-gateway is bound, for crowsnest.
    topology.gene((topology.Relation(name="vpn-gateway", role="provides"),)),
)


def speedtest(charm: ops.CharmBase, event: ops.ActionEvent) -> None:
    """A LibreSpeed test from inside gluetun's container, so it goes through the tunnel."""
    if not charm.unit.is_leader():
        event.fail("Run on the leader unit (only the leader operates the VPN)")
        return
    if not check(RealHttp()).connected:
        event.fail("VPN is not connected; speedtest would be blocked by the kill switch")
        return
    handle_speedtest(event, charm.unit.get_container(gluetun.decide.CONTAINER))


ACTIONS = {"speedtest": speedtest}


# ArrNA turns the recipe into an ops charm. charmcraft.yaml must declare the
# endpoints, options, actions and containers the genes use, and a unit test
# checks that it does.
class GluetunCharm(charm_class(RECIPE, actions=ACTIONS)):
    """Gluetun, built from RECIPE."""


if __name__ == "__main__":
    express(GluetunCharm)
