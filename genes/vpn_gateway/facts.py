# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import re
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network, ip_address, ip_network

from pydantic import BaseModel, Field, field_validator

from arrna import Fact, Settings

_PLAIN = re.compile(r"[0-9A-Fa-f:./]+")
# Only these may bypass the tunnel. CGNAT too, as some clusters use it.
# Link-local addresses never leave the node, so they cannot leak either. Released gluetun
# charms publish one (169.254.x.x/32) for the node's health checks.
_PRIVATE_V4 = tuple(
    IPv4Network(n)
    for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "169.254.0.0/16")
)
_PRIVATE_V6 = (IPv6Network("fc00::/7"), IPv6Network("fe80::/10"))


def _plain[T: (IPv4Network | IPv6Network, IPv4Address | IPv6Address)](ip: T) -> T:
    # ipaddress keeps any text after an IPv6 "%" as the scope ID, and the value reaches shell.
    if not _PLAIN.fullmatch(str(ip)):
        raise ValueError(f"not a plain address: {ip}")
    return ip


def _private(network: IPv4Network | IPv6Network) -> bool:
    if isinstance(network, IPv4Network):
        return any(network.subnet_of(p) for p in _PRIVATE_V4)
    return any(network.subnet_of(p) for p in _PRIVATE_V6)


class PublicNetworkError(ValueError):
    def __init__(self, network: IPv4Network | IPv6Network) -> None:
        super().__init__(f"not a private network: {network}")
        self.network = network


def split_cidrs(cidrs: str, *, hosts: bool = False) -> list[IPv4Network | IPv6Network]:
    """Normalized private networks from a comma or space separated list.

    Each one bypasses the tunnel, so a public range would leak while the VPN reads connected.
    With `hosts`, single public addresses pass too: the gateway adds the API server's.
    """
    networks = [_plain(ip_network(cidr, strict=False)) for cidr in cidrs.replace(",", " ").split()]
    for network in networks:
        if not _private(network) and not (
            hosts and network.num_addresses == 1 and network.is_global
        ):
            raise PublicNetworkError(network)
    return networks


def split_addresses(addresses: str) -> list[IPv4Address | IPv6Address]:
    return [_plain(ip_address(address)) for address in addresses.replace(",", " ").split()]


class VpnGatewayData(BaseModel):
    """What the VPN gateway publishes. Fields as in charmarr-lib.

    The pod's shell scripts use these values, so the addresses must be addresses.
    """

    routing_method: str = "pod-gateway"
    gateway_dns_name: str = Field(pattern=r"^[A-Za-z0-9.-]+$")
    vxlan_id: int = Field(default=42, ge=1, le=16777215)
    vxlan_ip_network: str = Field(default="172.16.0", pattern=r"^\d{1,3}\.\d{1,3}\.\d{1,3}$")
    vxlan_port: int = Field(default=4790, ge=1, le=65535)
    cluster_cidrs: str
    cluster_dns_ip: str
    vpn_connected: bool = False
    external_ip: str | None = None
    instance_name: str

    @field_validator("cluster_cidrs")
    @classmethod
    def _networks(cls, value: str) -> str:
        if not (networks := split_cidrs(value, hosts=True)):
            raise ValueError("no cluster CIDRs")
        return ",".join(str(n) for n in networks)

    @field_validator("cluster_dns_ip")
    @classmethod
    def _addresses(cls, value: str) -> str:
        return " ".join(str(a) for a in split_addresses(value))


class VpnGatewayRequest(BaseModel):
    instance_name: str


class GatewaySettings(Settings):
    vxlan_id: int = Field(default=42, ge=1, le=16777215)


class GatewayNetwork(Fact):
    """What clients reach directly instead of through the tunnel. Known once the VPN can run."""

    cluster_cidrs: str


class VpnState(Fact):
    """Whether traffic really leaves through the tunnel. Down is known, not Unknown."""

    connected: bool
    external_ip: str | None = None


class ClusterDns(Fact):
    ip: str


class ApiServer(Fact):
    """Where the Kubernetes API server really is.

    Cilium sends the service address there before the pod's firewall sees it, so a firewall
    that allows only the service CIDR cuts the charm off from Kubernetes.
    """

    addresses: tuple[str, ...]
    port: int
