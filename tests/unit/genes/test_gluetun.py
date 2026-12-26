# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The gluetun and vpn_gateway genes. The gluetun charm's own tests cover them through Juju."""

from ipaddress import ip_network
from typing import Any

import pytest
from pydantic import SecretStr, ValidationError

from arrna import Blocked, ConfigSecret, Unknown
from arrna.effects import RunService, WriteFile
from arrna.handlers import METRICS_FILE
from arrna.ports import HttpResponse, PortError
from arrna.testing import App, FakeKube, World
from genes import gluetun, vpn_client, vpn_gateway
from genes.gluetun import decide, observe
from genes.gluetun.facts import GluetunSettings
from genes.vpn_gateway.facts import ApiServer, ClusterDns, VpnGatewayData
from genes.vpn_gateway.observe import api_server, cluster_dns

KEY = ConfigSecret(content={"private-key": SecretStr("wg-key")})
NORDVPN = GluetunSettings(
    cluster_cidrs="10.1.0.0/16,10.152.183.0/24",
    vpn_provider="nordvpn",
    wireguard_private_key_secret=KEY,
)
GATEWAY_DATA = {
    "gateway_dns_name": "gluetun.media.svc.cluster.local",
    "cluster_cidrs": "10.1.0.0/16",
    "cluster_dns_ip": "10.152.183.10",
    "external_ip": "203.0.113.7",
    "instance_name": "gluetun",
}


class Internet:
    """Gluetun's API and Cloudflare's trace, which answers only through a working tunnel."""

    def __init__(self) -> None:
        self.gluetun = "running"
        self.tunnel_up = True

    def answer(self, method: str, url: str, body: Any) -> HttpResponse:
        if url.endswith("/v1/vpn/status"):
            return HttpResponse(status=200, body=f'{{"status": "{self.gluetun}"}}')
        if not self.tunnel_up:
            raise PortError("No answer from 1.1.1.1 (ConnectTimeout)")
        return HttpResponse(status=200, body="fl=1\nip=203.0.113.7\n")


def cluster(kube: FakeKube) -> None:
    kube.objects["EndpointSlice", "kubernetes"] = {
        "metadata": {"name": "kubernetes", "labels": {"kubernetes.io/service-name": "kubernetes"}},
        "endpoints": [{"addresses": ["192.168.0.132"]}],
        "ports": [{"port": 6443}],
    }
    kube.objects["Service", "coredns"] = {
        "metadata": {"name": "coredns"},
        "spec": {"clusterIP": "10.152.183.10"},
    }


def gateway(settings: GluetunSettings = NORDVPN) -> tuple[App, Internet]:
    app = App(
        "gluetun",
        (gluetun.GENE, gluetun.READINESS, vpn_gateway.GENE),
        settings=(settings,),
        containers=("gluetun", "gluetun-exporter"),
    )
    internet = Internet()
    app.fakes.http.answer = internet.answer
    cluster(app.fakes.kube)
    return app, internet


def settle(world: World, *apps: App) -> dict[str, Any]:
    """Settle, restarting pods whose template changed, as Kubernetes does."""
    for _ in range(3):
        reports = world.settle()
        if not any(report.pod_outdated for report in reports.values()):
            return reports
        for app in apps:
            app.fakes.kube.restart_pod(app.name)
    raise AssertionError("The pods change on every restart")


def test_clients_route_through_a_connected_gateway() -> None:
    app, _ = gateway()
    radarr = App("radarr", (vpn_client.GENE,), containers=("radarr",))
    world = World(app, radarr)
    world.relate("radarr:vpn-gateway", "gluetun:vpn-gateway")

    reports = settle(world, app, radarr)

    assert reports["gluetun"].active == ("VPN connected (203.0.113.7)",)
    published = app.fakes.relations.published["vpn-gateway"]
    # The API server stays off the tunnel, or a dead tunnel would cut the client's charm off.
    assert published["cluster_cidrs"] == "10.1.0.0/16,10.152.183.0/24,192.168.0.132/32"
    assert published["cluster_dns_ip"] == "10.152.183.10"
    assert reports["radarr"].waiting == ()
    service = app.fakes.services.plans["gluetun"]["services"]["gluetun"]
    assert service["environment"]["FIREWALL_OUTBOUND_SUBNETS"].endswith(",192.168.0.132/32")
    assert "charmarr_vpn_connected 1" in app.fakes.process.files[METRICS_FILE]
    template = app.fakes.kube.objects["StatefulSet", "gluetun"]["spec"]["template"]["spec"]
    assert [c["name"] for c in template["initContainers"]] == ["gateway-init"]
    gateway_settings = app.fakes.kube.objects["ConfigMap", "gluetun-gateway-settings"]["data"]
    assert 'DNS_LOCAL_SERVER="10.152.183.10"' in gateway_settings["settings.sh"]
    assert 'GATEWAY_ENABLE_DNSSEC="false"' in gateway_settings["settings.sh"]
    assert "192.168.0.132/32" in gateway_settings["settings.sh"]


def test_a_dead_tunnel_is_published_and_leaves_the_pod_alone() -> None:
    app, internet = gateway()
    radarr = App("radarr", (vpn_client.GENE,), containers=("radarr",))
    world = World(app, radarr)
    world.relate("radarr:vpn-gateway", "gluetun:vpn-gateway")
    settle(world, app, radarr)
    pod = app.fakes.kube.objects["StatefulSet", "gluetun"]["metadata"]["generation"]

    internet.tunnel_up = False
    reports = settle(world, app, radarr)

    assert reports["gluetun"].waiting == ("VPN not connected",)
    assert reports["radarr"].waiting == ("Waiting for VPN connection",)
    assert app.fakes.relations.published["vpn-gateway"]["vpn_connected"] is False
    assert app.fakes.kube.objects["StatefulSet", "gluetun"]["metadata"]["generation"] == pod


def test_only_gluetun_decides_readiness_never_its_exporter() -> None:
    app, _ = gateway()

    settle(World(app), app)

    plans = app.fakes.services.plans
    assert "gluetun-ready" in plans["gluetun"]["checks"]
    assert plans["gluetun-exporter"]["services"]
    assert not plans["gluetun-exporter"]["checks"]


def test_bad_config_leaves_the_pod_alone() -> None:
    app, _ = gateway(GluetunSettings(vpn_provider="nordvpn", wireguard_private_key_secret=KEY))

    report = app.run()

    assert report.blocked == ("cluster-cidrs config is required",)
    assert app.fakes.kube.writes == 0


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"vpn_type": "openvpn"}, "OpenVPN is not supported"),
        ({"vpn_provider": ""}, "vpn-provider config is required"),
        ({"wireguard_private_key_secret": None}, "wireguard-private-key-secret is required"),
        ({"vpn_provider": "mullvad"}, "wireguard-addresses is required for provider 'mullvad'"),
        ({"vpn_provider": "custom", "wireguard_addresses": "10.64.0.2/32"}, "vpn-endpoint-ip"),
        (
            {"vpn_provider": "custom", "wireguard_addresses": "a", "vpn_endpoint_ip": "b"},
            "wireguard-public-key",
        ),
        (
            {"wireguard_private_key_secret": ConfigSecret(content={})},
            "Secret not found or missing private-key",
        ),
        ({"custom_overrides": "[1]"}, "custom-overrides: custom-overrides must be a JSON object"),
        ({"custom_overrides": "{", "cluster_cidrs": ""}, "custom-overrides:"),
        ({"custom_overrides": '{"A": "1"}', "cluster_cidrs": ""}, "cluster-cidrs config is"),
        ({"cluster_cidrs": "10.1.0.0/16$(reboot)"}, "cluster-cidrs must be"),
        ({"cluster_cidrs": "10.1.0.0/16,fe80::%$(id)/128"}, "cluster-cidrs must be"),
        (
            {"custom_overrides": '{"A": "1"}', "cluster_cidrs": "10.1.0.0/16 x"},
            "cluster-cidrs must",
        ),
    ],
)
def test_config_blocks(changes: dict[str, Any], reason: str) -> None:
    result = decide.config(NORDVPN.model_copy(update=changes))

    assert isinstance(result, Blocked)
    assert result.reason.startswith(reason)


REJECTED = ["0.0.0.0/0", "::/0", "10.1.0.0/6", "8.8.8.0/24", "127.0.0.0/8", "169.0.0.0/8"]
ACCEPTED = [
    ("10.1.0.0/16", "10.1.0.0/16"),
    ("10.152.183.0/24", "10.152.183.0/24"),
    ("172.16.0.0/12", "172.16.0.0/12"),
    ("192.168.1.0/24", "192.168.1.0/24"),
    ("100.64.0.0/16", "100.64.0.0/16"),
    ("fd00::/64", "fd00::/64"),
    ("10.1.2.3/16", "10.1.0.0/16"),
    ("169.254.1.1/32", "169.254.1.1/32"),
    ("fe80::/64", "fe80::/64"),
]


@pytest.mark.parametrize("cidr", REJECTED)
def test_only_private_networks_bypass_the_tunnel(cidr: str) -> None:
    result = decide.config(NORDVPN.model_copy(update={"cluster_cidrs": f"10.1.0.0/16,{cidr}"}))
    with pytest.raises(ValidationError):
        VpnGatewayData.model_validate({**GATEWAY_DATA, "cluster_cidrs": f"10.1.0.0/16,{cidr}"})

    assert isinstance(result, Blocked)
    assert result.reason == (
        f"cluster-cidrs must only list private networks: {ip_network(cidr, strict=False)}"
    )


@pytest.mark.parametrize(("cidr", "normalized"), ACCEPTED)
def test_private_networks_bypass_the_tunnel(cidr: str, normalized: str) -> None:
    config = decide.config(NORDVPN.model_copy(update={"cluster_cidrs": cidr}))
    data = VpnGatewayData.model_validate({**GATEWAY_DATA, "cluster_cidrs": cidr})

    assert not isinstance(config, Blocked)
    assert config.cluster_cidrs == data.cluster_cidrs == normalized


def test_a_released_gateway_is_still_understood() -> None:
    # What gluetun-k8s revision 22 publishes on Canonical Kubernetes with Cilium.
    published = "10.1.0.0/16,10.152.183.0/24,192.168.0.132/32,169.254.42.127/32"

    data = VpnGatewayData.model_validate({**GATEWAY_DATA, "cluster_cidrs": published})

    assert data.cluster_cidrs == published


def test_a_public_api_server_still_bypasses_the_tunnel() -> None:
    config = decide.config(NORDVPN)
    assert not isinstance(config, Blocked)
    network = decide.network(config, ApiServer(addresses=("35.200.0.5", "2a00:1450::1"), port=443))

    data = VpnGatewayData.model_validate({**GATEWAY_DATA, "cluster_cidrs": network.cluster_cidrs})

    assert data.cluster_cidrs.endswith(",35.200.0.5/32,2a00:1450::1/128")
    assert isinstance(
        decide.config(NORDVPN.model_copy(update={"cluster_cidrs": "35.200.0.5/32"})), Blocked
    )


def test_a_custom_server_and_overrides() -> None:
    settings = NORDVPN.model_copy(
        update={
            "vpn_provider": "Custom",
            "wireguard_addresses": "10.64.0.2/32",
            "vpn_endpoint_ip": "192.0.2.1",
            "wireguard_public_key": "pub",
            "server_cities": "Amsterdam",
            "custom_overrides": '{"DOT": "on"}',
        }
    )

    config = decide.config(settings)
    assert not isinstance(config, Blocked)
    effects = decide.workload(config, ApiServer(addresses=("fd00::1",), port=6443)).effects

    service = next(e for e in effects if isinstance(e, RunService) and e.name == "gluetun")
    assert service.environment["VPN_ENDPOINT_PORT"] == "51820"
    assert service.environment["SERVER_CITIES"] == "Amsterdam"
    assert service.environment["DOT"] == "on"
    assert str(service.environment["FIREWALL_OUTBOUND_SUBNETS"]).endswith(",fd00::1/128")


def test_cluster_cidrs_reach_gluetun_comma_separated_and_normalized() -> None:
    config = decide.config(NORDVPN.model_copy(update={"cluster_cidrs": "10.1.2.3/16 fd00::1/64"}))
    assert not isinstance(config, Blocked)
    desired = decide.workload(config, ApiServer(addresses=("192.168.0.132",), port=6443))

    service = next(e for e in desired.effects if isinstance(e, RunService) and e.name == "gluetun")
    rules = next(e for e in desired.effects if isinstance(e, WriteFile))
    assert config.cluster_cidrs == "10.1.0.0/16,fd00::/64"
    assert service.environment["FIREWALL_OUTBOUND_SUBNETS"] == (
        "10.1.0.0/16,fd00::/64,192.168.0.132/32"
    )
    assert rules.content == (
        "iptables -I INPUT -s 10.1.0.0/16 -j ACCEPT\niptables -I INPUT -s fd00::/64 -j ACCEPT"
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"cluster_cidrs": "10.1.0.0/16,fe80::%$(id)/128"},
        {"cluster_cidrs": ""},
        {"cluster_dns_ip": "fe80::%$(id)"},
    ],
)
def test_gateway_data_holds_only_plain_addresses(changes: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        VpnGatewayData.model_validate({**GATEWAY_DATA, **changes})


def test_gateway_data_is_normalized() -> None:
    data = VpnGatewayData.model_validate(
        {**GATEWAY_DATA, "cluster_cidrs": "10.1.2.3/16, FD00::1/64", "cluster_dns_ip": "FD00::A"}
    )

    assert data.cluster_cidrs == "10.1.0.0/16,fd00::/64"
    assert data.cluster_dns_ip == "fd00::a"


@pytest.mark.parametrize(
    ("status", "trace", "connected"),
    [
        (HttpResponse(status=200, body='{"status": "stopped"}'), None, False),
        (HttpResponse(status=200, body="not json"), None, False),
        (PortError("refused"), None, False),
        (HttpResponse(status=200, body='{"status": "running"}'), HttpResponse(status=500), False),
        (
            HttpResponse(status=200, body='{"status": "running"}'),
            HttpResponse(status=200, body="ip=198.51.100.1"),
            True,
        ),
    ],
)
def test_the_tunnel_check(
    status: HttpResponse | PortError, trace: HttpResponse | None, connected: bool
) -> None:
    app, _ = gateway()

    def answer(method: str, url: str, body: Any) -> HttpResponse:
        found = status if url.endswith("/status") else trace
        if isinstance(found, PortError):
            raise found
        assert found is not None
        return found

    app.fakes.http.answer = answer

    assert observe.check(app.fakes.http).connected is connected


def test_the_cluster_is_found_or_waited_for() -> None:
    kube = FakeKube()
    assert isinstance(api_server(kube), Unknown)
    assert isinstance(cluster_dns(kube), Unknown)

    kube.objects["Service", "kube-dns"] = {"metadata": {}, "spec": {"clusterIP": "10.0.0.10"}}

    assert cluster_dns(kube) == ClusterDns(ip="10.0.0.10")
