# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from ipaddress import ip_address
from typing import Any

from arrna import Identity, Unknown
from arrna.ports import Kube
from genes.vpn_client.decide import INIT
from genes.vpn_client.facts import KillSwitchState
from genes.vpn_client.kill_switch import SCRIPT_PATH


def kill_switch(me: Identity, kube: Kube) -> KillSwitchState | Unknown:
    slices = kube.find(
        "discovery.k8s.io/v1",
        "EndpointSlice",
        "default",
        {"kubernetes.io/service-name": "kubernetes"},
    )
    addresses = sorted(
        {
            str(ip_address(address))
            for found in slices
            for endpoint in found.get("endpoints") or []
            for address in endpoint.get("addresses") or []
        }
    )
    ports = {port["port"] for found in slices for port in found.get("ports") or []}
    if not addresses or len(ports) != 1:
        return Unknown(reason="Waiting for the Kubernetes API server's address")
    pod = kube.get("v1", "Pod", me.unit.replace("/", "-"), me.model)
    return KillSwitchState(
        api_addresses=tuple(addresses), api_port=ports.pop(), pod_guarded=_guarded(pod)
    )


def _guarded(pod: dict[str, Any] | None) -> bool:
    """Whether the running pod set up the kill switch before its apps started."""
    if pod is None:
        return False
    containers = (pod.get("spec") or {}).get("initContainers") or []
    init = next((c for c in containers if c["name"] == INIT), None)
    if init is None or SCRIPT_PATH not in " ".join(init.get("command") or []):
        return False
    statuses = pod.get("status", {}).get("initContainerStatuses") or []
    status = next((s for s in statuses if s["name"] == INIT), {})
    return (status.get("state", {}).get("terminated") or {}).get("exitCode") == 0
