# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from arrna import Fact, Settings


class KillSwitchState(Fact):
    """What the kill switch must let through, and whether the running pod has it."""

    api_addresses: tuple[str, ...]
    """Where the Kubernetes API server really is. Cilium sends the service address there
    before the pod's firewall sees it, so allowing the service CIDR is not enough."""
    api_port: int
    pod_guarded: bool


class EgressSettings(Settings):
    unsafe_mode: bool = False
    """Let the app out without a VPN, showing the node's own address to the world."""


class EgressAllowed(Fact):
    """The app may run: behind a VPN gateway, or without one because the operator chose so."""

    through_vpn: bool
