# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from arrna import Peers
from arrna.ports import Http, PortError
from genes.crowsnest.facts import Fleet, Member
from genes.topology import CrowsnestData

POLL_TIMEOUT = 2.0


def fleet(peers: Peers[CrowsnestData], http: Http) -> Fleet:
    """Ask each member's topology endpoint once. One that does not answer is an offline node."""
    return Fleet(members=tuple(_member(peer.data, http) for peer in peers.ready))


def _member(data: CrowsnestData, http: Http) -> Member:
    # Older charms do not publish their name, but it is the first label of the service host.
    app = data.app_name or data.topology_url.split("//", 1)[-1].split(".", 1)[0]
    try:
        response = http.request("GET", data.topology_url, timeout=POLL_TIMEOUT)
    except PortError:
        return Member(app=app, model=data.model_name, metrics=None)
    ok = 200 <= response.status < 300
    return Member(app=app, model=data.model_name, metrics=response.body if ok else None)
