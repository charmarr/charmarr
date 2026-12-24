# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""SABnzbd must never reach the internet outside the VPN, unless the operator says so."""

from dataclasses import replace

import ops
from conftest import UNPROTECTED, Sabnzbd, published, storage, vpn
from ops import testing

CONFIG = ("ConfigMap", "sabnzbd-gateway-client-config")


def running(sabnzbd: Sabnzbd, state: testing.State) -> bool:
    status = state.get_container("sabnzbd").service_statuses.get("sabnzbd")
    return status == ops.pebble.ServiceStatus.ACTIVE


def test_without_a_gateway_it_is_blocked_and_nothing_starts(sabnzbd: Sabnzbd) -> None:
    state = sabnzbd.reconcile(sabnzbd.state(storage()))

    assert state.unit_status == testing.BlockedStatus(UNPROTECTED)
    assert not running(sabnzbd, state)
    assert not state.get_container("sabnzbd").plan.services
    assert CONFIG not in sabnzbd.kube.cluster.objects
    assert not (sabnzbd.folders["config"] / "sabnzbd.ini").exists()


def test_behind_a_gateway_it_runs_with_the_kill_switch(sabnzbd: Sabnzbd) -> None:
    gateway = vpn()

    state = sabnzbd.reconcile(sabnzbd.state(storage(), gateway))

    assert state.unit_status == testing.ActiveStatus()
    assert running(sabnzbd, state)
    assert published(state, gateway) == {"instance_name": "sabnzbd"}
    config = sabnzbd.kube.cluster.objects[CONFIG]["data"]
    assert "killswitch.sh" in config
    pod = sabnzbd.kube.pod_spec()
    assert [c["name"] for c in pod["initContainers"]] == ["vpn-route-init"]
    assert "killswitch.sh" in " ".join(pod["initContainers"][0]["command"])
    assert sabnzbd.kube.container("vpn-route-sidecar")


def test_a_removed_gateway_blocks_it_but_leaves_the_kill_switch_on_the_pod(
    sabnzbd: Sabnzbd,
) -> None:
    state = sabnzbd.reconcile(sabnzbd.state(storage(), vpn()))
    config = sabnzbd.kube.cluster.objects[CONFIG]["data"]
    pod = sabnzbd.kube.pod_spec()

    state = sabnzbd.reconcile(
        replace(state, relations={r for r in state.relations if r.endpoint != "vpn-gateway"})
    )

    assert state.unit_status == testing.BlockedStatus(UNPROTECTED)
    assert sabnzbd.kube.cluster.objects[CONFIG]["data"] == config
    assert sabnzbd.kube.pod_spec()["initContainers"] == pod["initContainers"]
    assert sabnzbd.kube.container("vpn-route-sidecar")
    assert any(v["name"] == "pod-gateway-config" for v in sabnzbd.kube.pod_spec()["volumes"])
    assert sabnzbd.kube.pod_spec()["dnsPolicy"] == "None"


def test_unsafe_mode_runs_it_without_a_gateway(sabnzbd: Sabnzbd) -> None:
    state = sabnzbd.reconcile(sabnzbd.state(storage(), config={"unsafe-mode": True}))

    assert state.unit_status == testing.ActiveStatus()
    assert running(sabnzbd, state)
    assert CONFIG not in sabnzbd.kube.cluster.objects
    assert not sabnzbd.kube.pod_spec().get("initContainers")


def test_unsafe_mode_off_again_blocks_it_without_a_gateway(sabnzbd: Sabnzbd) -> None:
    state = sabnzbd.reconcile(sabnzbd.state(storage(), config={"unsafe-mode": True}))

    state = sabnzbd.reconcile(replace(state, config={"unsafe-mode": False}))

    assert state.unit_status == testing.BlockedStatus(UNPROTECTED)


def test_waits_while_the_vpn_is_down(sabnzbd: Sabnzbd) -> None:
    state = sabnzbd.reconcile(sabnzbd.state(storage(), vpn(connected=False)))

    assert state.unit_status == testing.WaitingStatus("Waiting for VPN connection")


def test_unsafe_mode_is_a_metric(sabnzbd: Sabnzbd) -> None:
    sabnzbd.reconcile(sabnzbd.state(storage()))

    assert "charmarr_unsafe_mode_enabled 0.0" in sabnzbd.served_metrics()
