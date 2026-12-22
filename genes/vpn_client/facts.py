# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from arrna import Fact


class KillSwitchState(Fact):
    """What the kill switch must let through, and whether the running pod has it."""

    api_addresses: tuple[str, ...]
    """Where the Kubernetes API server really is. Cilium sends the service address there
    before the pod's firewall sees it, so allowing the service CIDR is not enough."""
    api_port: int
    pod_guarded: bool
