# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from conftest import API_SERVER, APP, CUSTOM, NORDVPN, Charm, environment


def test_gluetun_waits_for_a_privileged_pod(charm: Charm) -> None:
    state = charm.hook(charm.state(NORDVPN))

    assert charm.container("gluetun")["securityContext"] == {"privileged": True}
    assert environment(state) == {}

    charm.kube.restart_pod(APP)
    state = charm.hook(state)

    assert environment(state)["VPN_SERVICE_PROVIDER"] == "nordvpn"


def test_gluetun_runs_wireguard_with_the_users_key(charm: Charm) -> None:
    config = NORDVPN | {"server-countries": "Netherlands", "server-cities": "Amsterdam"}

    state = charm.deploy(charm.state(config))

    assert environment(state) == {
        "VPN_SERVICE_PROVIDER": "nordvpn",
        "VPN_TYPE": "wireguard",
        "WIREGUARD_PRIVATE_KEY": "wg-private-key",
        "VPN_BLOCK_OTHER_TRAFFIC": "true",
        "FIREWALL_OUTBOUND_SUBNETS": f"10.1.0.0/16,10.152.183.0/24,{API_SERVER}/32",
        "DOT": "off",
        "SERVER_COUNTRIES": "Netherlands",
        "SERVER_CITIES": "Amsterdam",
    }


def test_the_api_server_is_let_out_once(charm: Charm) -> None:
    cidrs = f"10.1.0.0/16,{API_SERVER}/32"

    state = charm.deploy(charm.state(NORDVPN | {"cluster-cidrs": cidrs}))

    assert environment(state)["FIREWALL_OUTBOUND_SUBNETS"] == cidrs


def test_a_custom_server_gets_its_endpoint_and_key(charm: Charm) -> None:
    state = charm.deploy(charm.state(CUSTOM | {"vpn-endpoint-port": 1637, "dns-over-tls": True}))

    assert (
        environment(state).items()
        >= {
            "VPN_SERVICE_PROVIDER": "custom",
            "WIREGUARD_ADDRESSES": "10.64.0.2/32",
            "VPN_ENDPOINT_IP": "192.0.2.1",
            "VPN_ENDPOINT_PORT": "1637",
            "WIREGUARD_PUBLIC_KEY": "server-public-key",
            "DOT": "on",
        }.items()
    )


def test_the_cluster_may_reach_gluetun(charm: Charm) -> None:
    state = charm.deploy(charm.state(NORDVPN))

    assert charm.file(state, "gluetun", "/iptables/post-rules.txt") == (
        "iptables -I INPUT -s 10.1.0.0/16 -j ACCEPT\niptables -I INPUT -s 10.152.183.0/24 -j ACCEPT"
    )


def test_gluetun_is_ready_when_it_knows_its_public_ip(charm: Charm) -> None:
    state = charm.deploy(charm.state(NORDVPN))

    check = state.get_container("gluetun").plan.checks["gluetun-ready"]
    assert check.http == {"url": "http://localhost:8000/v1/publicip/ip"}


def test_the_exporter_reads_gluetun(charm: Charm) -> None:
    state = charm.deploy(charm.state(NORDVPN))

    exporter = state.get_container("gluetun-exporter").plan.services["gluetun-exporter"]
    assert exporter.command == "/opt/gluetun-exporter"
    assert exporter.environment == {
        "GLUETUN_URL": "http://localhost:8000",
        "EXPORTER_PORT": "8001",
        "EXPORTER_INTERVAL": "30",
    }


def test_the_pod_routes_for_its_clients(charm: Charm) -> None:
    charm.deploy(charm.state(NORDVPN | {"vxlan-id": 7}))

    settings = charm.kube.get("ConfigMap", "gluetun-gateway-settings")
    assert settings is not None
    assert 'VXLAN_ID="7"' in settings["data"]["settings.sh"]
    init = charm.container("gateway-init")
    sidecar = charm.container("gateway-sidecar")
    assert init is not None and sidecar is not None
    assert init["securityContext"] == {"privileged": True}
    assert sidecar["securityContext"] == {"capabilities": {"add": ["NET_ADMIN"]}}
    volumes = charm.statefulset()["spec"]["template"]["spec"]["volumes"]
    assert {"name": "gateway-config", "configMap": {"name": "gluetun-gateway-settings"}} in volumes


def test_a_vpn_flap_does_not_restart_the_pod(charm: Charm) -> None:
    state = charm.deploy(charm.state(NORDVPN))
    generation = charm.statefulset()["metadata"]["generation"]

    charm.gluetun.tunnel_up = False
    charm.gluetun.running = False
    state = charm.hook(state)
    charm.gluetun.tunnel_up = charm.gluetun.running = True
    charm.hook(state)

    assert charm.statefulset()["metadata"]["generation"] == generation


def test_a_settled_charm_writes_nothing(charm: Charm) -> None:
    state = charm.deploy(charm.state(NORDVPN))
    writes = len(charm.kube.writes)

    charm.hook(state)

    assert len(charm.kube.writes) == writes
