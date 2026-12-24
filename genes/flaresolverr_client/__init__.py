# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""FlareSolverr, related to Prowlarr, as an indexer proxy in it. Without the relation, the proxy goes."""

from arrna import Gene, Handler, Need
from genes.flaresolverr_client import decide
from genes.flaresolverr_client.facts import FlareProxy, FlareSolverrData
from genes.flaresolverr_client.handlers import add_proxy, remove_proxy

GENE = Gene(
    name="flaresolverr_client",
    needs=(Need(endpoint=decide.ENDPOINT, model=FlareSolverrData),),
    decide=decide.proxy,
    handlers={FlareProxy: Handler(apply=add_proxy, remove=remove_proxy)},
)
