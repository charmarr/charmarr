# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""One deployment per test module: gluetun, its own WireGuard server, and the probe as client.

The server lives in `wg-server.yaml`, so no outside VPN, key or secret is needed. The probe
(`tests/charms/vpn-probe`) is a pod behind the kill switch that only waits, for commands run in
it. Each module gets its own model, so CI runs them side by side.
"""

import jubilant
import pytest

from tests.integration.helpers import (
    CHARM_DIR,
    GLUETUN,
    PROBE,
    PROBE_IMAGE,
    SERVER,
    cluster_cidrs,
    in_server,
    kube,
    kubectl,
    packed,
    probe,
    resources,
    settle,
)


@pytest.fixture(scope="module")
def juju(juju: jubilant.Juju) -> jubilant.Juju:
    kubectl(juju, "apply", "-f", str(SERVER))
    kubectl(juju, "wait", "--for=condition=ready", "pod/wg-server", "--timeout=300s")
    key = juju.add_secret("vpn-key", {"private-key": in_server(juju, "cat /keys/client")})
    juju.deploy(
        str(packed(CHARM_DIR)),
        app=GLUETUN,
        trust=True,
        resources=resources(CHARM_DIR),
        config={
            "vpn-provider": "custom",
            "vpn-endpoint-ip": kube(juju, "get", "pod", "wg-server")["status"]["podIP"],
            "wireguard-public-key": in_server(juju, "wg pubkey < /keys/server"),
            "wireguard-addresses": "100.64.0.2/32",
            "wireguard-private-key-secret": str(key),
            "cluster-cidrs": cluster_cidrs(),
        },
    )
    juju.cli("grant-secret", "vpn-key", GLUETUN)
    juju.deploy(str(probe()), app=PROBE, trust=True, resources={"probe-image": PROBE_IMAGE})
    juju.integrate(f"{PROBE}:vpn-gateway", f"{GLUETUN}:vpn-gateway")
    settle(juju)
    return juju
