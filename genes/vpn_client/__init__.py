# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Routes the pod's traffic through a VPN gateway, with pod-gateway's VXLAN client.

With `kill_switch`, a firewall in the pod lets nothing out but through the tunnel and into
the cluster, so a broken tunnel cannot leak traffic. See `genes.vpn_client.kill_switch`.

With `required`, the gene derives `EgressAllowed`: blocked without a gateway unless the
`unsafe-mode` option is on. The app's service must depend on it too. The gene itself does,
so a removed relation leaves the routes and the kill switch in place while the app may still
run. Only `unsafe-mode` takes them away.
"""

from arrna import Desired, Gene, Identity, Need, Peers
from genes.vpn_client import observe
from genes.vpn_client.decide import (
    ENDPOINT,
    egress,
    guarded_egress,
    guarded_route,
    route,
    unsafe_mode_gauge,
)
from genes.vpn_client.facts import EgressAllowed, KillSwitchState
from genes.vpn_gateway.facts import VpnGatewayData


def gene(*, kill_switch: bool = False, required: bool = False) -> Gene:
    needs = (Need(endpoint=ENDPOINT, model=VpnGatewayData),)
    if not required:
        if not kill_switch:
            return Gene(name="vpn_client", needs=needs, decide=route)
        return Gene(
            name="vpn_client", needs=needs, observe=observe.kill_switch, decide=guarded_route
        )

    # `allowed` is not read: asking for it keeps the pod as it is while egress is blocked.
    def plain(me: Identity, peers: Peers[VpnGatewayData], allowed: EgressAllowed) -> Desired:
        return route(me, peers)

    def guarded(
        me: Identity,
        peers: Peers[VpnGatewayData],
        state: KillSwitchState,
        allowed: EgressAllowed,
    ) -> Desired:
        return guarded_route(me, peers, state)

    return Gene(
        name="vpn_client",
        needs=needs,
        observe=observe.kill_switch if kill_switch else (),
        derive=guarded_egress if kill_switch else egress,
        decide=guarded if kill_switch else plain,
    )


GENE = gene()

# On every unit, like the relation metrics it is read with.
UNSAFE_MODE_GAUGE = Gene(name="vpn_unsafe_mode", decide=unsafe_mode_gauge, every_unit=True)
