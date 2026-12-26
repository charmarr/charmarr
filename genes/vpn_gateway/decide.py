# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import hashlib

from arrna import Active, Desired, Identity, Waiting
from arrna.effects import KubeObject, Metrics, MetricSample, PodPart, Publish
from genes.vpn_gateway.facts import (
    ClusterDns,
    GatewayNetwork,
    GatewaySettings,
    VpnGatewayData,
    VpnState,
)

ENDPOINT = "vpn-gateway"
IMAGE = "ghcr.io/angelnu/pod-gateway:v1.13.0"
INIT = "gateway-init"
SIDECAR = "gateway-sidecar"
VOLUME = "gateway-config"
HASH = "charmarr.io/gateway-config-hash"
FIRST_DYNAMIC_IP = 20
DEFAULT_LOCAL_CIDRS = "10.0.0.0/8 192.168.0.0/16"
MOUNTS = [{"name": VOLUME, "mountPath": "/config"}]


def config_map(me: Identity) -> str:
    return f"{me.app}-gateway-settings"


def pod_parts(
    me: Identity, settings: GatewaySettings, network: GatewayNetwork, dns: ClusterDns
) -> Desired:
    """pod-gateway's VXLAN end and its DHCP and DNS server, once the VPN can run.

    They must not depend on the VPN's state, or the pod would restart whenever it flaps.
    """
    defaults = VpnGatewayData.model_fields
    direct = " ".join(network.cluster_cidrs.replace(",", " ").split())
    data = {
        "settings.sh": "\n".join(
            [
                f'VXLAN_ID="{settings.vxlan_id}"',
                f'VXLAN_IP_NETWORK="{defaults["vxlan_ip_network"].default}"',
                f'VXLAN_PORT="{defaults["vxlan_port"].default}"',
                f'VXLAN_GATEWAY_FIRST_DYNAMIC_IP="{FIRST_DYNAMIC_IP}"',
                # The DNS server sends cluster names here, the rest through the VPN. Left
                # unset, it guesses from /etc/resolv.conf, which gluetun rewrites.
                f'DNS_LOCAL_SERVER="{dns.ip}"',
                # Its image trusts only the root key retired in 2026, so it rejects every
                # answer. The resolver it asks through the VPN checks DNSSEC itself.
                'GATEWAY_ENABLE_DNSSEC="false"',
                # pod-gateway's own firewall lets out only these, and its defaults may miss
                # the cluster DNS.
                f'VPN_LOCAL_CIDRS="{DEFAULT_LOCAL_CIDRS} {direct}"',
            ]
        ),
        "nat.conf": "",
    }
    # The pod reads these files only when it starts, so a change must restart it.
    content = "".join(f"{name}={data[name]}" for name in sorted(data))
    digest = hashlib.sha256(content.encode()).hexdigest()[:8]
    manifest = {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": {"name": config_map(me), "namespace": me.model},
        "data": data,
    }
    init = {
        "image": IMAGE,
        "command": ["/bin/sh", "-c"],
        "args": ["/bin/gateway_init.sh"],
        "securityContext": {"privileged": True},
        "volumeMounts": MOUNTS,
    }
    sidecar = {
        "image": IMAGE,
        "command": ["/bin/gateway_sidecar.sh"],
        "securityContext": {"capabilities": {"add": ["NET_ADMIN"]}},
        "volumeMounts": MOUNTS,
        "ports": [
            {"name": "dhcp", "containerPort": 67, "protocol": "UDP"},
            {"name": "dns", "containerPort": 53, "protocol": "UDP"},
        ],
    }
    return Desired.of(
        KubeObject(manifest=manifest),
        PodPart(kind="init-container", name=INIT, value=init),
        PodPart(kind="container", name=SIDECAR, value=sidecar),
        PodPart(kind="volume", name=VOLUME, value={"configMap": {"name": config_map(me)}}),
        PodPart(kind="annotation", name=HASH, value=digest),
    )


def publish(
    me: Identity,
    settings: GatewaySettings,
    network: GatewayNetwork,
    dns: ClusterDns,
    vpn: VpnState,
) -> Desired:
    """Tells the clients how to route through this pod, and whether the VPN is up."""
    values = {
        "gateway_dns_name": f"{me.app}-endpoints.{me.model}.svc.cluster.local",
        "vxlan_id": settings.vxlan_id,
        "cluster_cidrs": network.cluster_cidrs,
        "cluster_dns_ip": dns.ip,
        "vpn_connected": vpn.connected,
        "external_ip": vpn.external_ip,
        "instance_name": me.app,
    }
    status = (
        Active(message=f"VPN connected ({vpn.external_ip})")
        if vpn.connected
        else Waiting(reason="VPN not connected")
    )
    gauge = Metrics(
        name="charmarr_vpn_connected",
        help="Does traffic really leave through the VPN tunnel (1) or not (0)",
        samples=(MetricSample(value=1 if vpn.connected else 0),),
    )
    return Desired.of(
        Publish(endpoint=ENDPOINT, model=VpnGatewayData, values=values), gauge, status=status
    )
