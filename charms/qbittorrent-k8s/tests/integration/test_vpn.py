# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Behind gluetun, qBittorrent runs with the VPN routes and the kill switch in its pod."""

import jubilant

from tests.integration.helpers import (
    GLUETUN,
    QBITTORRENT,
    deploy_gluetun,
    kube,
    kubectl,
    settle,
)


def test_without_a_gateway_it_blocks_unless_unsafe_mode_is_on(juju: jubilant.Juju) -> None:
    juju.config(QBITTORRENT, {"unsafe-mode": "false"})

    juju.wait(lambda s: s.apps[QBITTORRENT].app_status.current == "blocked", timeout=300, delay=3)

    message = juju.status().apps[QBITTORRENT].app_status.message
    assert message == "Waiting for vpn-gateway relation (or set unsafe-mode=true)", message


def test_qbittorrent_and_gluetun_are_active_when_related(juju: jubilant.Juju) -> None:
    deploy_gluetun(juju)
    # Gluetun's pod restarts once for its gateway. A client started meanwhile finds no gateway.
    juju.wait(lambda s: s.apps[GLUETUN].is_active, timeout=900, delay=3)
    juju.integrate(f"{QBITTORRENT}:vpn-gateway", f"{GLUETUN}:vpn-gateway")
    settle(juju)

    status = juju.status()
    assert status.apps[QBITTORRENT].is_active
    assert status.apps[GLUETUN].is_active


def test_the_statefulset_has_the_vpn_containers(juju: jubilant.Juju) -> None:
    pod = kube(juju, "get", "statefulset", QBITTORRENT)["spec"]["template"]["spec"]

    assert "vpn-route-init" in [c["name"] for c in pod["initContainers"]]
    assert "vpn-route-sidecar" in [c["name"] for c in pod["containers"]]


def test_the_kill_switch_is_in_the_pod(juju: jubilant.Juju) -> None:
    done = kubectl(
        juju,
        "exec", f"{QBITTORRENT}-0", "-c", "vpn-route-sidecar", "--",
        "iptables", "-S", "CHARMARR-KILL-SWITCH",
    )  # fmt: skip

    assert done.returncode == 0, done.stderr
