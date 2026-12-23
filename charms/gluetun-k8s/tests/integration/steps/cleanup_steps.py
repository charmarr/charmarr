# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Cleanup and kill switch step definitions for gluetun-k8s integration tests."""

import jubilant
from pytest_bdd import then, when

from charmarr_lib.testing import wait_for_active_idle
from tests.integration.helpers import (
    PROBE,
    PROBE_CONFIGMAP,
    can_reach_internet,
    configmap_exists,
    get_pod_containers,
    has_kill_switch,
)

GATEWAY_INIT = "vpn-route-init"
GATEWAY_SIDECAR = "vpn-route-sidecar"


@when("the vpn-gateway relation is removed")
def remove_vpn_gateway_relation(juju: jubilant.Juju) -> None:
    app = juju.status().apps.get(PROBE)
    if app and "vpn-gateway" in app.relations:
        juju.remove_relation(f"{PROBE}:vpn-gateway", "gluetun:vpn-gateway")
        wait_for_active_idle(juju)


@then("the probe should have a kill switch")
def kill_switch_present(juju: jubilant.Juju) -> None:
    assert has_kill_switch(juju), "The kill switch's firewall chain is not in the probe's pod"


@then("the probe should not be able to reach external IPs")
def probe_cannot_reach_external(juju: jubilant.Juju) -> None:
    assert not can_reach_internet(juju), "The probe reached the internet with the VPN down"


@then("the probe should be able to reach external IPs")
def probe_can_reach_external(juju: jubilant.Juju) -> None:
    assert can_reach_internet(juju), "The probe cannot reach the internet without a gateway"


@then("the probe should not have gateway-init container")
def no_gateway_init(juju: jubilant.Juju) -> None:
    info = get_pod_containers(juju, PROBE)
    assert GATEWAY_INIT not in info.init_containers, (
        f"gateway-init still present: {info.init_containers}"
    )


@then("the probe should not have gateway-sidecar container")
def no_gateway_sidecar(juju: jubilant.Juju) -> None:
    info = get_pod_containers(juju, PROBE)
    assert GATEWAY_SIDECAR not in info.containers, (
        f"gateway-sidecar still present: {info.containers}"
    )


@then("no gateway-client ConfigMap for the probe should exist")
def no_gateway_configmap(juju: jubilant.Juju) -> None:
    assert not configmap_exists(juju, PROBE_CONFIGMAP), (
        "Gateway client ConfigMap still exists after relation removal"
    )
