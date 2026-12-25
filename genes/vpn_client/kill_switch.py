# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The kill switch: a firewall in the pod's own network, set before any app starts.

Every container in a pod shares one network, so these rules hold for the app and the charm
alike, whatever the cluster's CNI. Only the gateway containers have NET_ADMIN to change them.
"""

from ipaddress import ip_address

from genes.vpn_client.facts import KillSwitchState
from genes.vpn_gateway.facts import VpnGatewayData, split_cidrs

SCRIPT = "killswitch.sh"
SCRIPT_PATH = f"/config/{SCRIPT}"
CHAIN = "CHARMARR-KILL-SWITCH"
TUNNEL = "vxlan0"


def script(gateway: VpnGatewayData, state: KillSwitchState) -> str:
    allowed: dict[str, list[str]] = {"iptables": [], "ip6tables": []}
    for network in split_cidrs(gateway.cluster_cidrs, hosts=True):
        allowed[_tool(network.version)].append(f"-d {network}")
    for address in state.api_addresses:
        tool = _tool(ip_address(address).version)
        allowed[tool].append(f"-d {address} -p tcp --dport {state.api_port}")
    lines = [
        "set -eu",
        "# Drop first, so nothing gets out while the rules are built.",
        "for ipt in iptables ip6tables; do",
        "  $ipt -P OUTPUT DROP",
        f"  $ipt -N {CHAIN} 2>/dev/null || $ipt -F {CHAIN}",
        f"  $ipt -C OUTPUT -j {CHAIN} 2>/dev/null || $ipt -A OUTPUT -j {CHAIN}",
        f"  $ipt -A {CHAIN} -o lo -j ACCEPT",
        f"  $ipt -A {CHAIN} -o {TUNNEL} -j ACCEPT",
        "  # Replies, such as to the kubelet's health checks from the node.",
        f"  $ipt -A {CHAIN} -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT",
        "done",
        *(
            f"{tool} -A {CHAIN} {rule} -j ACCEPT"
            for tool, rules in allowed.items()
            for rule in rules
        ),
        "for ipt in iptables ip6tables; do",
        f"  $ipt -A {CHAIN} -j REJECT",
        "done",
        "",
    ]
    return "\n".join(lines)


def _tool(version: int) -> str:
    return "iptables" if version == 4 else "ip6tables"
