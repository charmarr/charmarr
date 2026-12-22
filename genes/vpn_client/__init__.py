# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Routes the pod's traffic through a VPN gateway, with pod-gateway's VXLAN client.

With `kill_switch`, a firewall in the pod lets nothing out but through the tunnel and into
the cluster, so a broken tunnel cannot leak traffic. See `genes.vpn_client.kill_switch`.
"""

from arrna import Gene, Need
from genes.vpn_client import observe
from genes.vpn_client.decide import ENDPOINT, guarded_route, route
from genes.vpn_gateway.facts import VpnGatewayData


def gene(*, kill_switch: bool = False) -> Gene:
    needs = (Need(endpoint=ENDPOINT, model=VpnGatewayData),)
    if not kill_switch:
        return Gene(name="vpn_client", needs=needs, decide=route)
    return Gene(name="vpn_client", needs=needs, observe=observe.kill_switch, decide=guarded_route)


GENE = gene()
