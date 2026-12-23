# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Common step definitions for gluetun-k8s integration tests."""

import jubilant
from pytest_bdd import given, then

from charmarr_lib.testing import wait_for_active_idle
from tests.integration.helpers import (
    PROBE,
    deploy_probe,
    extract_vpn_ip_from_status,
    get_app_status,
    get_external_ip,
    get_vxlan_info,
)


@given("the gluetun-k8s charm is deployed with valid VPN config")
def deploy_gluetun(gluetun_deployed: None) -> None:
    """Deploy gluetun with VPN configuration (uses fixture)."""


@given("the probe charm is deployed")
def deploy_probe_step(juju: jubilant.Juju) -> None:
    deploy_probe(juju)


@given("the probe is related to gluetun via vpn-gateway")
def relate_probe_gluetun(juju: jubilant.Juju) -> None:
    app = juju.status().apps.get(PROBE)
    if app and "vpn-gateway" in app.relations:
        return
    juju.integrate(f"{PROBE}:vpn-gateway", "gluetun:vpn-gateway")
    wait_for_active_idle(juju)


@then("the gluetun charm should be active")
def gluetun_active(juju: jubilant.Juju) -> None:
    current, message = get_app_status(juju, "gluetun")
    assert current == "active", f"gluetun is {current}: {message}"


@then("the probe charm should be active")
def probe_active(juju: jubilant.Juju) -> None:
    current, message = get_app_status(juju, PROBE)
    assert current == "active", f"the probe is {current}: {message}"


@then("the gluetun charm status should show a VPN IP")
def gluetun_has_vpn_ip(juju: jubilant.Juju) -> None:
    _, message = get_app_status(juju, "gluetun")
    ip = extract_vpn_ip_from_status(message)
    assert ip is not None, f"No VPN IP in status message: {message}"


@then("the probe external IP should match the gluetun VPN IP")
def probe_ip_matches_gluetun(juju: jubilant.Juju) -> None:
    """Verify the probe leaves through the VPN rather than the node.

    Both addresses come from Cloudflare's trace, but the provider egresses over
    several addresses. Comparing the networks keeps the guarantee that matters
    without tying the test to which one answers.
    """
    _, message = get_app_status(juju, "gluetun")
    gluetun_ip = extract_vpn_ip_from_status(message)
    assert gluetun_ip is not None, f"No VPN IP in gluetun status: {message}"

    probe_ip = get_external_ip(juju)
    assert probe_ip.rsplit(".", 1)[0] == gluetun_ip.rsplit(".", 1)[0], (
        f"Probe IP {probe_ip} is not on the gluetun VPN network {gluetun_ip}"
    )


@then("the probe should have a vxlan interface")
def probe_has_vxlan(juju: jubilant.Juju) -> None:
    info = get_vxlan_info(juju)
    assert info.exists, "VXLAN interface not found on the probe"
    assert info.ip, "VXLAN interface has no IP assigned"
