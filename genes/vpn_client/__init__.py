# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Routes the pod's traffic through a VPN gateway, with pod-gateway's VXLAN client."""

from arrna import Gene, Need
from genes.vpn_client.decide import ENDPOINT, route
from genes.vpn_client.facts import VpnGatewayData

GENE = Gene(
    name="vpn_client",
    needs=(Need(endpoint=ENDPOINT, model=VpnGatewayData),),
    decide=route,
)
