# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""A download client must never reach the internet outside the VPN, unless the operator says so."""

import json
from typing import Any

from arrna import Desired, Gene, Peers, Report
from arrna._peers import gather_peers
from arrna.effects import RunService
from arrna.testing import App
from genes import vpn_client
from genes.vpn_client.decide import UNPROTECTED
from genes.vpn_client.facts import EgressAllowed, EgressSettings
from genes.vpn_gateway.facts import VpnGatewayData

GATEWAY = {
    "gateway_dns_name": "gluetun.vpn.svc.cluster.local",
    "cluster_cidrs": "10.1.0.0/16,10.152.183.0/24",
    "cluster_dns_ip": "10.152.183.10",
    "vpn_connected": True,
    "instance_name": "gluetun",
}
CONFIG = ("ConfigMap", "qbittorrent-gateway-client-config")


def service(allowed: EgressAllowed) -> Desired:
    return Desired.of(RunService(container="qbittorrent", name="qbittorrent", command="qbit"))


class Client:
    """A download client: its service and the VPN client both depend on `EgressAllowed`."""

    def __init__(self, *, unsafe: bool = False) -> None:
        recipe = [
            Gene(name="app", containers=("qbittorrent",), decide=service),
            vpn_client.gene(kill_switch=True, required=True),
        ]
        settings = [EgressSettings(unsafe_mode=unsafe)]
        self.app = App(
            "qbittorrent", recipe, containers=("qbittorrent",), model="media", settings=settings
        )
        self.gateway: str | None = json.dumps(GATEWAY)
        self.kube.objects["EndpointSlice", "kubernetes"] = {
            "metadata": {
                "name": "kubernetes",
                "namespace": "default",
                "labels": {"kubernetes.io/service-name": "kubernetes"},
            },
            "endpoints": [{"addresses": ["192.168.0.132"]}],
            "ports": [{"name": "https", "port": 6443}],
        }

    def run(self) -> Report:
        related = ("gluetun",) if self.gateway is not None else ()
        base = self.app.base({"vpn-gateway": related})
        published = {"gluetun": self.gateway}.items() if self.gateway is not None else ()
        need = next(n for n in self.app.recipe.needs if n.endpoint == "vpn-gateway")
        base[Peers[VpnGatewayData]] = gather_peers(need, published, lambda _: None)
        return self.app.run(base)

    def settle(self) -> Report:
        """Run like Juju would: again after the pod restarted, until nothing changes."""
        for _ in range(5):
            report = self.run()
            if report.pod_outdated:
                self.kube.restart_pod("qbittorrent")
            elif not report.changed:
                return report
        raise AssertionError("Still changing")

    @property
    def kube(self) -> Any:
        return self.app.fakes.kube

    def pod(self) -> dict[str, Any]:
        return self.kube.objects["StatefulSet", "qbittorrent"]["spec"]["template"]["spec"]

    def running(self) -> bool:
        return self.app.fakes.services.running("qbittorrent", "qbittorrent")


def test_without_a_gateway_nothing_runs_and_it_says_why() -> None:
    client = Client()
    client.gateway = None

    report = client.run()

    assert report.blocked == (UNPROTECTED,)
    assert not client.running()
    assert CONFIG not in client.kube.objects


def test_behind_a_gateway_the_app_runs_with_the_kill_switch() -> None:
    client = Client()

    report = client.settle()

    assert report.blocked == ()
    assert client.running()
    assert "killswitch.sh" in client.kube.objects[CONFIG]["data"]


def test_a_removed_gateway_leaves_the_kill_switch_in_place() -> None:
    client = Client()
    client.settle()
    pod = client.pod()

    client.gateway = None
    report = client.settle()

    # The app may still be running. Without its routes and firewall it would leak.
    assert report.blocked == (UNPROTECTED,)
    assert "killswitch.sh" in client.kube.objects[CONFIG]["data"]
    assert client.pod()["initContainers"] == pod["initContainers"]


def test_a_gateway_whose_data_is_not_ready_yet_counts_as_related() -> None:
    client = Client()
    client.gateway = ""

    report = client.run()

    assert UNPROTECTED not in report.blocked


def test_unsafe_mode_runs_the_app_without_a_gateway_and_takes_the_kill_switch_away() -> None:
    client = Client(unsafe=True)
    client.settle()
    client.gateway = None

    report = client.settle()

    assert report.blocked == ()
    assert client.running()
    assert CONFIG not in client.kube.objects
    assert not any(c["name"] == "vpn-route-init" for c in client.pod().get("initContainers") or [])


def test_a_gateway_not_ready_yet_does_not_start_an_unguarded_app() -> None:
    client = Client()
    client.gateway = ""

    client.settle()

    assert not client.running()


def test_a_guarded_app_keeps_running_while_the_gateway_data_is_not_ready() -> None:
    client = Client()
    client.settle()
    client.gateway = ""

    client.settle()

    assert client.running()
