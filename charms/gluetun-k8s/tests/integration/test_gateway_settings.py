# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""A change to the gateway reaches the client, which keeps working."""

import jubilant

from tests.integration.helpers import (
    GLUETUN,
    TUNNEL_END,
    client_settings,
    cluster_cidrs,
    in_probe,
    settle,
)


def test_gateway_settings_reach_the_client(juju: jubilant.Juju) -> None:
    cidrs = f"{cluster_cidrs()},192.168.254.0/24"
    juju.config(GLUETUN, {"vxlan-id": 100, "cluster-cidrs": cidrs})
    # The client's pod fails to start until the gateway's restarted pod answers.
    settle(juju, restarting=True)

    settings = client_settings(juju)
    assert settings["VXLAN_ID"] == "100"
    assert "192.168.254.0/24" in settings["NOT_ROUTED_TO_GATEWAY_CIDRS"].split()
    assert in_probe(juju, f"ping -c1 -W3 {TUNNEL_END}"), "the probe lost the tunnel"
