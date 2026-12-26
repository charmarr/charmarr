# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The VPN connects, and the client's traffic takes it."""

import jubilant

from tests.integration.helpers import (
    CLUSTER_NAME,
    GLUETUN,
    INTERNET,
    TUNNEL_END,
    client_settings,
    in_probe,
    resolves,
)


def test_the_vpn_connects(juju: jubilant.Juju) -> None:
    message = juju.status().apps[GLUETUN].app_status.message
    assert message.startswith("VPN connected ("), message


def test_the_client_goes_through_the_tunnel(juju: jubilant.Juju) -> None:
    assert in_probe(juju, "ip -4 addr show dev vxlan0 | grep -q inet"), "the probe has no vxlan0"
    assert client_settings(juju)["VXLAN_ID"] == "42"
    assert in_probe(juju, f"ping -c1 -W3 {TUNNEL_END}"), "the probe cannot reach the tunnel's end"
    assert in_probe(juju, INTERNET), "the probe cannot reach the internet through the VPN"


def test_the_client_looks_names_up_through_the_tunnel(juju: jubilant.Juju) -> None:
    assert in_probe(juju, "grep -q '^nameserver 172.16.0.1$' /etc/resolv.conf"), (
        "the probe does not ask the gateway's DNS"
    )
    assert in_probe(juju, resolves("example.com")), "the probe cannot look up outside names"
    assert in_probe(juju, resolves(CLUSTER_NAME)), "the probe cannot look up cluster names"
