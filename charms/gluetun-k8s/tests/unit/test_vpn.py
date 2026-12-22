# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import pytest
from conftest import APP, CLUSTER_DNS, MODEL, NORDVPN, Charm, gateway, published
from ops import testing


def test_clients_get_the_gateway_and_the_tunnel(charm: Charm) -> None:
    qbittorrent, sabnzbd = gateway("qbittorrent"), gateway("sabnzbd")

    state = charm.deploy(charm.state(NORDVPN | {"vxlan-id": 7}, qbittorrent, sabnzbd))

    assert state.unit_status == testing.ActiveStatus("VPN connected (203.0.113.7)")
    data = published(state, qbittorrent)
    assert data == published(state, sabnzbd)
    assert data is not None
    assert (
        data.items()
        >= {
            "gateway_dns_name": f"{APP}-endpoints.{MODEL}.svc.cluster.local",
            "vxlan_id": 7,
            "cluster_dns_ip": CLUSTER_DNS,
            "vpn_connected": True,
            "external_ip": "203.0.113.7",
            "instance_name": APP,
        }.items()
    )
    assert data["cluster_cidrs"].startswith("10.1.0.0/16,10.152.183.0/24")


def test_cluster_dns_may_be_called_kube_dns(charm: Charm) -> None:
    service = charm.kube.cluster.objects.pop(("Service", "coredns"))
    charm.kube.cluster.objects["Service", "kube-dns"] = service
    relation = gateway()

    state = charm.deploy(charm.state(NORDVPN, relation))

    assert (published(state, relation) or {}).get("cluster_dns_ip") == CLUSTER_DNS


def test_a_vpn_that_is_down_is_published_as_down(charm: Charm) -> None:
    relation = gateway()
    state = charm.deploy(charm.state(NORDVPN, relation))

    charm.gluetun.running = False
    charm.gluetun.tunnel_up = False
    state = charm.hook(state)

    assert state.unit_status == testing.WaitingStatus("VPN not connected")
    assert (published(state, relation) or {}).items() >= {
        "vpn_connected": False,
        "external_ip": None,
    }.items()


def test_the_charm_waits_for_pebble(charm: Charm) -> None:
    containers = {
        testing.Container("gluetun", can_connect=False),
        testing.Container("gluetun-exporter", can_connect=False),
    }

    state = charm.deploy(charm.state(NORDVPN, containers=containers))

    assert state.unit_status == testing.WaitingStatus("Waiting for Pebble")


def test_tells_crowsnest_where_its_topology_is(charm: Charm) -> None:
    crowsnest = testing.Relation("crowsnest", remote_app_name="crowsnest")

    state = charm.deploy(charm.state(NORDVPN, crowsnest))

    assert published(state, crowsnest) == {
        "topology_url": f"http://{APP}.{MODEL}.svc.cluster.local:9099/metrics",
        "app_name": APP,
        "model_name": MODEL,
    }


@pytest.mark.xfail(strict=True, reason="Today the charm trusts gluetun's cached public IP")
def test_a_dead_tunnel_is_down_even_when_gluetun_says_otherwise(charm: Charm) -> None:
    relation = gateway()
    state = charm.deploy(charm.state(NORDVPN, relation))

    charm.gluetun.tunnel_up = False
    state = charm.hook(state)

    assert state.unit_status == testing.WaitingStatus("VPN not connected")
    assert (published(state, relation) or {}).get("vpn_connected") is False


@pytest.mark.xfail(strict=True, reason="Today the hook retries gluetun's API for ~13s, twice")
def test_a_down_vpn_does_not_stall_the_hook(charm: Charm) -> None:
    state = charm.deploy(charm.state(NORDVPN))

    charm.gluetun.running = charm.gluetun.tunnel_up = False
    charm.hook(state)

    assert charm.clock.slept == 0


@pytest.mark.xfail(strict=True, reason="Today the Istio ztunnel address is still published")
def test_clients_get_only_the_cluster_cidrs(charm: Charm) -> None:
    relation = gateway()

    state = charm.deploy(charm.state(NORDVPN, relation))

    assert (published(state, relation) or {}).get("cluster_cidrs") == NORDVPN["cluster-cidrs"]
