# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from arrna import Absent, Desired, Peers
from genes.arr_app.facts import ArrApi
from genes.flaresolverr_client.facts import FlareProxy, FlareSolverrData

ENDPOINT = "flaresolverr"


def proxy(peers: Peers[FlareSolverrData], api: ArrApi) -> Desired:
    if peers.ready:
        return Desired.of(FlareProxy(api=api, url=peers.ready[0].data.url))
    if peers.pending:
        return Desired()
    return Desired.of(Absent(effect=FlareProxy(api=api)))
