# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from arrna.ports import Http, PortError
from genes.gluetun.facts import VpnConfig
from genes.vpn_gateway.facts import VpnState

CONTROL = "http://localhost:8000"
# Cloudflare answers with the address the request came from. The charm shares the pod's
# network with gluetun, so this request leaves through the tunnel, or not at all.
TRACE = "https://1.1.1.1/cdn-cgi/trace"


def tunnel(config: VpnConfig, http: Http) -> VpnState:
    """Only with a config gluetun can run. See `check`."""
    return check(http)


def check(http: Http) -> VpnState:
    """Whether traffic really leaves through the tunnel.

    Gluetun's own status stays "running", and its public IP stays set, long after a
    tunnel dies. Asking gluetun first keeps traffic that is not tunnelled, before gluetun
    and its firewall run, from counting as connected.
    """
    try:
        status = http.request("GET", f"{CONTROL}/v1/vpn/status", timeout=3)
        if status.status != 200 or status.data().get("status") != "running":
            return VpnState(connected=False)
        trace = http.request("GET", TRACE, timeout=5)
    except (PortError, ValueError, AttributeError):
        return VpnState(connected=False)
    found = dict(line.split("=", 1) for line in trace.body.splitlines() if "=" in line)
    if trace.status != 200 or not found.get("ip"):
        return VpnState(connected=False)
    return VpnState(connected=True, external_ip=found["ip"])
