# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The client's firewall keeps it off the internet while the VPN is down."""

import uuid

import jubilant

from tests.integration.helpers import (
    CLUSTER_NAME,
    GLUETUN,
    INTERNET,
    answered,
    api_server,
    in_probe,
    in_server,
    resolves,
    status,
)


def test_the_firewall_is_in_the_client(juju: jubilant.Juju) -> None:
    assert in_probe(juju, "iptables -S CHARMARR-KILL-SWITCH", container="vpn-route-sidecar")


def test_a_dropped_vpn_is_reported_and_leaks_nothing(juju: jubilant.Juju) -> None:
    in_server(juju, "ip link set wg0 down")

    assert not in_probe(juju, INTERNET), "the probe reached the internet with the VPN down"
    # A new name, so no cache can answer: only a DNS server outside the VPN could.
    assert not in_probe(juju, answered(f"{uuid.uuid4().hex}.example.com")), (
        "the probe looked up a name outside the VPN"
    )
    assert in_probe(juju, resolves(CLUSTER_NAME)), "the probe lost the cluster's names"
    assert in_probe(juju, f"nc -z -w5 {api_server()}"), "the probe's charm lost Kubernetes"
    juju.wait(lambda s: status(s, GLUETUN) == "VPN not connected", timeout=120, delay=2)

    in_server(juju, "ip link set wg0 up")
    juju.wait(lambda s: status(s, GLUETUN).startswith("VPN connected"), timeout=120, delay=2)
    assert in_probe(juju, INTERNET), "the probe did not get the VPN back"
