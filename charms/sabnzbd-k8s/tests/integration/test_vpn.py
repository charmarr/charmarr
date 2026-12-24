# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""SABnzbd runs behind a gluetun VPN gateway, with the pod's traffic routed through it.

Needs a real WireGuard key in WIREGUARD_PRIVATE_KEY, so it is skipped without one. This suite
deploys SABnzbd itself, without unsafe-mode, so it uses no shared fixture.
"""

import os

import jubilant
import pytest

from tests.integration.helpers import (
    CHARM_DIR,
    GLUETUN,
    SABNZBD,
    STORAGE,
    cluster_cidrs,
    deploy_storage,
    ensure_model,
    other_charm,
    packed,
    pod,
    resources,
    settle,
)

pytestmark = pytest.mark.skipif(
    not os.environ.get("WIREGUARD_PRIVATE_KEY"), reason="WIREGUARD_PRIVATE_KEY is required"
)


@pytest.fixture(scope="module")
def juju(juju: jubilant.Juju) -> jubilant.Juju:
    ensure_model(juju)
    deploy_storage(juju)
    gluetun = other_charm("gluetun-k8s")
    key = juju.add_secret("vpn-key", {"private-key": os.environ["WIREGUARD_PRIVATE_KEY"]})
    juju.deploy(
        str(gluetun),
        app=GLUETUN,
        trust=True,
        resources=resources(CHARM_DIR.parent / "gluetun-k8s"),
        config={
            "vpn-provider": "protonvpn",
            "cluster-cidrs": cluster_cidrs(),
            "wireguard-private-key-secret": str(key),
        },
    )
    juju.cli("grant-secret", "vpn-key", GLUETUN)
    juju.deploy(str(packed(CHARM_DIR)), app=SABNZBD, trust=True, resources=resources(CHARM_DIR))
    juju.integrate(f"{SABNZBD}:media-storage", f"{STORAGE}:media-storage")
    # Gluetun's pod restarts once for its gateway. A client started meanwhile finds no gateway.
    settle_without_sabnzbd(juju)
    juju.integrate(f"{SABNZBD}:vpn-gateway", f"{GLUETUN}:vpn-gateway")
    settle(juju)
    return juju


def settle_without_sabnzbd(juju: jubilant.Juju) -> None:
    """SABnzbd is blocked until the gateway is related, so only the others are waited for."""
    juju.wait(
        lambda s: jubilant.all_active(s, GLUETUN, STORAGE),
        error=jubilant.any_error,
        timeout=900,
        delay=3,
        successes=3,
    )


def test_sabnzbd_and_gluetun_are_active(juju: jubilant.Juju) -> None:
    status = juju.status()

    assert status.apps[SABNZBD].is_active
    assert status.apps[GLUETUN].is_active


def test_the_statefulset_has_the_vpn_containers(juju: jubilant.Juju) -> None:
    spec = pod(juju)

    assert "vpn-route-init" in [c["name"] for c in spec["initContainers"]]
    assert "vpn-route-sidecar" in [c["name"] for c in spec["containers"]]
