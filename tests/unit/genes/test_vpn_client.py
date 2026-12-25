# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from typing import Any

import pytest

from radarr_like import Radarr

GATEWAY = {
    "gateway_dns_name": "gluetun.media.svc.cluster.local",
    "cluster_cidrs": "10.1.0.0/16, 10.152.183.0/24",
    "cluster_dns_ip": "10.152.183.10",
    "vpn_connected": True,
    "instance_name": "gluetun",
}


def pod(radarr: Radarr) -> dict[str, Any]:
    return radarr.fakes.kube.objects["StatefulSet", "radarr"]["spec"]["template"]


def names(items: list[dict[str, Any]] | None) -> list[str]:
    return [item["name"] for item in items or []]


def test_gateway_routes_the_pod(radarr: Radarr) -> None:
    radarr.relate("vpn-gateway", "gluetun", GATEWAY)

    report = radarr.settle()

    settings = radarr.fakes.kube.objects["ConfigMap", "radarr-gateway-client-config"]
    assert (
        'NOT_ROUTED_TO_GATEWAY_CIDRS="10.1.0.0/16 10.152.183.0/24"'
        in settings["data"]["settings.sh"]
    )
    assert names(pod(radarr)["spec"]["initContainers"]) == ["vpn-route-init"]
    sidecar = next(
        c for c in pod(radarr)["spec"]["containers"] if c["name"] == "vpn-route-sidecar"
    )
    assert sidecar["command"][:2] == ["/bin/sh", "-c"]
    assert "trap" in sidecar["command"][2]
    # Not /usr/bin/dig, which Ubuntu 26.04's AppArmor breaks in containers too.
    init = pod(radarr)["spec"]["initContainers"][0]
    assert all("cp /usr/bin/dig /tmp/bin/dig" in c["command"][2] for c in (init, sidecar))
    assert "charmarr.io/gateway-client-config-hash" in pod(radarr)["metadata"]["annotations"]
    # The gateway answers DNS across the tunnel, so outside names never leave outside the VPN.
    assert pod(radarr)["spec"]["dnsPolicy"] == "None"
    assert pod(radarr)["spec"]["dnsConfig"]["nameservers"] == ["172.16.0.1"]
    assert pod(radarr)["spec"]["dnsConfig"]["searches"][0] == "media.svc.cluster.local"
    assert radarr.fakes.relations.published["vpn-gateway"] == {"instance_name": "radarr"}
    assert report.waiting == ()


def test_new_gateway_settings_restart_the_pod(radarr: Radarr) -> None:
    radarr.relate("vpn-gateway", "gluetun", GATEWAY)
    radarr.settle()
    before = pod(radarr)["metadata"]["annotations"]["charmarr.io/gateway-client-config-hash"]

    radarr.relate("vpn-gateway", "gluetun", {**GATEWAY, "vxlan_id": 7})
    report = radarr.run()

    assert report.pod_outdated
    assert (
        pod(radarr)["metadata"]["annotations"]["charmarr.io/gateway-client-config-hash"] != before
    )


def test_gateway_gone_removes_the_routes(radarr: Radarr) -> None:
    radarr.relate("vpn-gateway", "gluetun", GATEWAY)
    radarr.settle()

    radarr.unrelate("vpn-gateway", "gluetun")
    radarr.settle()

    assert names(pod(radarr)["spec"].get("initContainers")) == []
    assert "vpn-route-sidecar" not in names(pod(radarr)["spec"]["containers"])
    assert ("ConfigMap", "radarr-gateway-client-config") not in radarr.fakes.kube.objects
    assert pod(radarr)["spec"]["dnsPolicy"] == "ClusterFirst"
    assert "dnsConfig" not in pod(radarr)["spec"]


def test_unreadable_gateway_data_leaves_the_routes(radarr: Radarr) -> None:
    radarr.relate("vpn-gateway", "gluetun", GATEWAY)
    radarr.settle()

    radarr.relate("vpn-gateway", "gluetun", "{}")
    radarr.settle()

    assert names(pod(radarr)["spec"]["initContainers"]) == ["vpn-route-init"]


@pytest.mark.parametrize("cidrs", ["fe80::%$(id)/128", "10.1.0.0/16,0.0.0.0/0", "10.1.0.0/6"])
def test_a_gateway_bypassing_the_tunnel_is_not_trusted(radarr: Radarr, cidrs: str) -> None:
    radarr.relate("vpn-gateway", "gluetun", {**GATEWAY, "cluster_cidrs": cidrs})

    radarr.settle()

    assert ("ConfigMap", "radarr-gateway-client-config") not in radarr.fakes.kube.objects


def test_waits_while_the_tunnel_is_down(radarr: Radarr) -> None:
    radarr.relate("vpn-gateway", "gluetun", {**GATEWAY, "vpn_connected": False})

    report = radarr.settle()

    assert "Waiting for VPN connection" in report.waiting
