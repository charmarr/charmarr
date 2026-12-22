# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from typing import Any

from arrna import Identity, Unknown
from arrna.ports import Kube
from genes.vpn_client.decide import INIT
from genes.vpn_client.facts import KillSwitchState
from genes.vpn_client.kill_switch import SCRIPT_PATH
from genes.vpn_gateway.observe import api_server


def kill_switch(me: Identity, kube: Kube) -> KillSwitchState | Unknown:
    api = api_server(kube)
    if isinstance(api, Unknown):
        return api
    pod = kube.get("v1", "Pod", me.unit.replace("/", "-"), me.model)
    return KillSwitchState(
        api_addresses=api.addresses, api_port=api.port, pod_guarded=_guarded(pod)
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
