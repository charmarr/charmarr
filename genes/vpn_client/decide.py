# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import hashlib

from arrna import Absent, Blocked, Desired, Identity, Peers, Unknown, Waiting
from arrna.contract import AnyEffect
from arrna.effects import KubeObject, Metrics, MetricSample, PodPart, Publish
from genes.vpn_client import kill_switch
from genes.vpn_client.facts import EgressAllowed, EgressSettings, KillSwitchState
from genes.vpn_gateway.facts import VpnGatewayData, VpnGatewayRequest

ENDPOINT = "vpn-gateway"
IMAGE = "ghcr.io/angelnu/pod-gateway:v1.13.0"
INIT = "vpn-route-init"
SIDECAR = "vpn-route-sidecar"
VOLUME = "pod-gateway-config"
HASH = "charmarr.io/gateway-client-config-hash"

# Ubuntu 26.04's AppArmor confines any /usr/bin/dig, also in containers, and forbids it to
# signal itself: it crashes on exit, and pod-gateway's scripts stop. A copy elsewhere is not
# confined.
_UNCONFINED_DIG = "mkdir -p /tmp/bin && cp /usr/bin/dig /tmp/bin/dig && export PATH=/tmp/bin:$PATH"
# The gateway may still be starting, or restarting its own pod. Failing would crash the
# container and show the app in error until a retry got through, so it retries here instead.
# client_init.sh changes the routes as it goes and fails on routes an earlier attempt left,
# so each retry starts from the routes the pod had before the first.
_INIT_COMMAND = (
    f"{_UNCONFINED_DIG}\n"
    + """\
attempts=120
pristine=/tmp/pristine-routes
# A restarted init container finds the routes its predecessor left halfway.
if ! ip route show default | grep -q .; then
    restored_default_gw=$(ip route show | awk '/ via / {print $3; exit}')
    if [ -n "$restored_default_gw" ]; then
        echo "Restoring default route via $restored_default_gw left by a failed attempt"
        ip route add default via "$restored_default_gw"
    fi
fi
ip -4 route show table main > "$pristine"
restore_routes() {
    if ip link show vxlan0 > /dev/null 2>&1; then
        ip link del vxlan0 || return 1
    fi
    ip -4 route flush table main || return 1
    # The default route needs its gateway's link route back first.
    { grep -v ' via ' "$pristine"; grep ' via ' "$pristine"; } | while read -r route; do
        ip route add $route || exit 1
    done
}
attempt=1
until /bin/client_init.sh; do
    restore_routes || exit 1
    [ "$attempt" -lt "$attempts" ] || exit 1
    attempt=$((attempt + 1))
    echo "The VPN gateway is not ready yet, retrying in 5s (attempt $attempt of $attempts)"
    sleep 5
done
"""
)
# Before the routes change, so the pod is never open. If it fails, the pod does not start.
_GUARDED_INIT_COMMAND = f"/bin/sh -eu {kill_switch.SCRIPT_PATH} || exit 1\n{_INIT_COMMAND}"
# pod-gateway's client_sidecar.sh, except that it keeps retrying a gateway that is down.
# The upstream one exits when a reconnect fails, and the container then crash-loops with a
# growing back-off, so the app stays cut off for minutes after the gateway is back. It also
# ignores TERM, which holds every pod restart for the whole grace period.
_SIDECAR_COMMAND = (
    f"{_UNCONFINED_DIG}\n"
    + """\
. /default_config/settings.sh
. /config/settings.sh
trap 'exit 0' TERM
while true; do
    while ping -c "$CONNECTION_RETRY_COUNT" "$VXLAN_IP_NETWORK.1" > /dev/null; do
        sleep 10 & wait $!
    done
    echo "Reconnecting to the VPN gateway"
    until /bin/client_init.sh; do
        echo "The VPN gateway is not back yet, retrying in 5s"
        sleep 5 & wait $!
    done
done
"""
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


def _dns(me: Identity, gateway: VpnGatewayData) -> dict[str, object]:
    """The gateway's DNS server: outside names through the VPN, cluster names as before."""
    domain = "svc.cluster.local"
    return {
        "nameservers": [f"{gateway.vxlan_ip_network}.1"],
        "searches": [f"{me.model}.{domain}", domain, "cluster.local"],
        "options": [{"name": "ndots", "value": "5"}],
    }


def _container(gateway: VpnGatewayData, command: list[str]) -> dict[str, object]:
    return {
        "image": IMAGE,
        "command": command,
        "securityContext": {"capabilities": {"add": ["NET_ADMIN"]}},
        "env": [{"name": "gateway", "value": gateway.gateway_dns_name}],
        "volumeMounts": [{"name": VOLUME, "mountPath": "/config"}],
    }


def _parts(
    me: Identity, gateway: VpnGatewayData | None, state: KillSwitchState | None = None
) -> list[AnyEffect]:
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
            # Kubernetes' default. Removed, Kubernetes would write it back.
            PodPart(kind="pod-field", name="dnsPolicy", value="ClusterFirst"),
            Absent(effect=PodPart(kind="pod-field", name="dnsConfig")),
        ]
    data = {"settings.sh": settings(gateway)}
    init = _INIT_COMMAND
    if state is not None:
        data[kill_switch.SCRIPT] = kill_switch.script(gateway, state)
        init = _GUARDED_INIT_COMMAND
    # The pod reads these files only when it starts, so a change must restart it.
    content = "".join(f"{name}={data[name]}" for name in sorted(data))
    digest = hashlib.sha256(content.encode()).hexdigest()[:8]
    return [
        KubeObject(manifest={**manifest, "data": data}),
        PodPart(
            kind="init-container", name=INIT, value=_container(gateway, ["/bin/sh", "-c", init])
        ),
        PodPart(
            kind="container",
            name=SIDECAR,
            value=_container(gateway, ["/bin/sh", "-c", _SIDECAR_COMMAND]),
        ),
        PodPart(kind="volume", name=VOLUME, value={"configMap": {"name": config_map(me)}}),
        PodPart(kind="annotation", name=HASH, value=digest),
        # The cluster DNS would look up outside names outside the VPN.
        PodPart(kind="pod-field", name="dnsPolicy", value="None"),
        PodPart(kind="pod-field", name="dnsConfig", value=_dns(me, gateway)),
    ]


def _old_policies(me: Identity) -> list[AnyEffect]:
    """The NetworkPolicy kill switch charmarr-lib made. Cilium's is absent elsewhere."""
    metadata = {"namespace": me.model}
    return [
        Absent(
            effect=KubeObject(
                manifest={
                    "apiVersion": "networking.k8s.io/v1",
                    "kind": "NetworkPolicy",
                    "metadata": {**metadata, "name": f"{me.app}-vpn-killswitch"},
                }
            )
        ),
        Absent(
            effect=KubeObject(
                manifest={
                    "apiVersion": "cilium.io/v2",
                    "kind": "CiliumNetworkPolicy",
                    "metadata": {**metadata, "name": f"{me.app}-vpn-killswitch-cilium"},
                }
            )
        ),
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


def guarded_route(me: Identity, peers: Peers[VpnGatewayData], state: KillSwitchState) -> Desired:
    """As `route`, with a firewall that lets traffic out only through the tunnel.

    Without a gateway the pod runs without the firewall too, so an app that must never reach
    the internet directly has to refuse to run then.
    """
    plain = route(me, peers)
    if not peers.ready:
        effects = plain.effects
    else:
        gateway = peers.ready[0].data
        effects = (plain.effects[0], *_parts(me, gateway, state))
    # Until the pod has its own firewall, the old policies are all that guard it.
    gone = not peers.ready and not peers.pending
    retired = _old_policies(me) if state.pod_guarded or gone else []
    return Desired.of(*effects, *retired, status=plain.status)


UNPROTECTED = "Waiting for vpn-gateway relation (or set unsafe-mode=true)"


def egress(peers: Peers[VpnGatewayData], settings: EgressSettings) -> EgressAllowed | Blocked:
    """Whether the app may run: related to a gateway, even one not ready yet, or unsafe-mode."""
    if peers.ready or peers.pending:
        return EgressAllowed(through_vpn=True)
    if settings.unsafe_mode:
        return EgressAllowed(through_vpn=False)
    return Blocked(reason=UNPROTECTED)


def guarded_egress(
    peers: Peers[VpnGatewayData], settings: EgressSettings, state: KillSwitchState
) -> EgressAllowed | Blocked | Unknown:
    """As `egress`, but a gateway not ready yet lets the app run only in a pod that is guarded.

    A new pod gets its firewall only from a ready gateway, so it would start without one.
    """
    allowed = egress(peers, settings)
    if peers.pending and not peers.ready and not state.pod_guarded:
        return Unknown(reason="Waiting for the VPN gateway")
    return allowed


def unsafe_mode_gauge(settings: EgressSettings) -> Desired:
    """Lets the charm alert when `unsafe-mode` is on and no gateway is related."""
    return Desired.of(
        Metrics(
            name="charmarr_unsafe_mode_enabled",
            help=(
                "1 when the download client is configured to accept traffic "
                "without a vpn-gateway relation (config: unsafe-mode=true), "
                'else 0. Combine with charmarr_relation_bound{relation="vpn-gateway"} '
                "to detect downloads outside the tunnel."
            ),
            samples=(MetricSample(value=1 if settings.unsafe_mode else 0),),
        )
    )
