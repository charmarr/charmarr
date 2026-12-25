# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import re
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network, ip_address, ip_network

from pydantic import BaseModel, Field, field_validator

from arrna import Fact, Settings

_PLAIN = re.compile(r"[0-9A-Fa-f:./]+")


def _plain[T: (IPv4Network | IPv6Network, IPv4Address | IPv6Address)](ip: T) -> T:
    # ipaddress keeps any text after an IPv6 "%" as the scope ID, and the value reaches shell.
    if not _PLAIN.fullmatch(str(ip)):
        raise ValueError(f"not a plain address: {ip}")
    return ip


def split_cidrs(cidrs: str) -> list[IPv4Network | IPv6Network]:
    """Normalized networks from a comma or space separated list."""
    return [_plain(ip_network(cidr, strict=False)) for cidr in cidrs.replace(",", " ").split()]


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
        if not (networks := split_cidrs(value)):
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
