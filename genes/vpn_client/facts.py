# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from pydantic import BaseModel, Field


class VpnGatewayData(BaseModel):
    """What the VPN gateway publishes. Fields as in charmarr-lib."""

    routing_method: str = "pod-gateway"
    gateway_dns_name: str
    vxlan_id: int = Field(default=42, ge=1, le=16777215)
    vxlan_ip_network: str = "172.16.0"
    vxlan_port: int = Field(default=4790, ge=1, le=65535)
    cluster_cidrs: str
    cluster_dns_ip: str
    vpn_connected: bool = False
    external_ip: str | None = None
    instance_name: str


class VpnGatewayRequest(BaseModel):
    instance_name: str
