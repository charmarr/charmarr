# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import hashlib

from arrna import Absent, Desired, Identity, Peers, Waiting
from arrna.contract import AnyEffect
from arrna.effects import KubeObject, PodPart, Publish
from genes.vpn_client.facts import VpnGatewayData, VpnGatewayRequest

ENDPOINT = "vpn-gateway"
IMAGE = "ghcr.io/angelnu/pod-gateway:v1.13.0"
INIT = "vpn-route-init"
SIDECAR = "vpn-route-sidecar"
VOLUME = "pod-gateway-config"
HASH = "charmarr.io/gateway-client-config-hash"

# A route left by an earlier attempt that failed halfway would make the next one fail too.
_INIT_COMMAND = """\
if ! ip route show default | grep -q .; then
    restored_default_gw=$(ip route show | awk '/ via / {print $3; exit}')
    if [ -n "$restored_default_gw" ]; then
        echo "Restoring default route via $restored_default_gw left by a failed attempt"
        ip route add default via "$restored_default_gw"
    fi
    unset restored_default_gw
fi
exec /bin/client_init.sh
"""
# The script ignores TERM, which holds every pod restart for the whole grace period.
_SIDECAR_COMMAND = (
    "/bin/client_sidecar.sh & child=$!; trap 'kill $child; exit 0' TERM; wait $child"
)


def config_map(me: Identity) -> str:
    return f"{me.app}-gateway-client-config"


def settings(gateway: VpnGatewayData) -> str:
    cidrs = " ".join(gateway.cluster_cidrs.replace(",", " ").split())
    return "\n".join(
        [
            f'K8S_DNS_IPS="{gateway.cluster_dns_ip}"',
            f'NOT_ROUTED_TO_GATEWAY_CIDRS="{cidrs}"',
            f'VXLAN_ID="{gateway.vxlan_id}"',
            f'VXLAN_IP_NETWORK="{gateway.vxlan_ip_network}"',
            f'VXLAN_PORT="{gateway.vxlan_port}"',
        ]
    )


def _container(gateway: VpnGatewayData, command: list[str]) -> dict[str, object]:
    return {
        "image": IMAGE,
        "command": command,
        "securityContext": {"capabilities": {"add": ["NET_ADMIN"]}},
        "env": [{"name": "gateway", "value": gateway.gateway_dns_name}],
        "volumeMounts": [{"name": VOLUME, "mountPath": "/config"}],
    }


def _parts(me: Identity, gateway: VpnGatewayData | None) -> list[AnyEffect]:
    manifest = {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": {"name": config_map(me), "namespace": me.model},
    }
    if gateway is None:
        return [
            Absent(effect=KubeObject(manifest=manifest)),
            Absent(effect=PodPart(kind="init-container", name=INIT)),
            Absent(effect=PodPart(kind="container", name=SIDECAR)),
            Absent(effect=PodPart(kind="volume", name=VOLUME)),
            Absent(effect=PodPart(kind="annotation", name=HASH)),
        ]
    content = settings(gateway)
    # The pod reads the settings only when it starts, so a change must restart it.
    digest = hashlib.sha256(f"settings.sh={content}".encode()).hexdigest()[:8]
    return [
        KubeObject(manifest={**manifest, "data": {"settings.sh": content}}),
        PodPart(
            kind="init-container",
            name=INIT,
            value=_container(gateway, ["/bin/sh", "-c", _INIT_COMMAND]),
        ),
        PodPart(
            kind="container",
            name=SIDECAR,
            value=_container(gateway, ["/bin/sh", "-c", _SIDECAR_COMMAND]),
        ),
        PodPart(kind="volume", name=VOLUME, value={"configMap": {"name": config_map(me)}}),
        PodPart(kind="annotation", name=HASH, value=digest),
    ]


def route(me: Identity, peers: Peers[VpnGatewayData]) -> Desired:
    """Send the pod's traffic through the gateway, or stop doing so when it is gone."""
    request = Publish(endpoint=ENDPOINT, model=VpnGatewayRequest, values={"instance_name": me.app})
    if not peers.ready:
        # A gateway whose data cannot be read yet may still be there: leave the routes alone.
        return Desired.of(request) if peers.pending else Desired.of(request, *_parts(me, None))
    gateway = peers.ready[0].data
    status = None if gateway.vpn_connected else Waiting(reason="Waiting for VPN connection")
    return Desired.of(request, *_parts(me, gateway), status=status)
