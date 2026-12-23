# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Without the relation, the client is put back as it was."""

import jubilant

from tests.integration.helpers import (
    GLUETUN,
    INTERNET,
    PROBE,
    TUNNEL_END,
    in_probe,
    kube,
    kubectl,
    settle,
)


def test_without_the_relation_the_client_is_left_alone(juju: jubilant.Juju) -> None:
    juju.remove_relation(f"{PROBE}:vpn-gateway", f"{GLUETUN}:vpn-gateway")
    settle(juju)

    pod = kube(juju, "get", "statefulset", PROBE)["spec"]["template"]["spec"]
    containers = [c["name"] for c in pod["containers"] + (pod.get("initContainers") or [])]
    assert not {"vpn-route-init", "vpn-route-sidecar"} & set(containers), containers
    assert pod["dnsPolicy"] == "ClusterFirst" and "dnsConfig" not in pod
    assert kubectl(juju, "get", "configmap", f"{PROBE}-gateway-client-config").returncode != 0
    assert not in_probe(juju, f"ping -c1 -W3 {TUNNEL_END}"), "the probe still uses the tunnel"
    assert in_probe(juju, INTERNET), "the probe is still locked in"
