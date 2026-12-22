# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Makes the pod a VPN gateway for other pods, with pod-gateway's VXLAN server.

The VPN app provides `GatewayNetwork` once it can run, and `VpnState`. Clients use
`genes.vpn_client`.
"""

from arrna import Gene
from genes.vpn_gateway import observe
from genes.vpn_gateway.decide import ENDPOINT, pod_parts, publish

GENE = Gene(
    name="vpn_gateway",
    observe=observe.cluster_dns,
    decide=(pod_parts, publish),
    endpoints=(ENDPOINT,),
)
