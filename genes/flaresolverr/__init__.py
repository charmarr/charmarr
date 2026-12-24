# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""FlareSolverr: its service and native metrics, and its URL for the indexer managers."""

from arrna import Gene
from genes import arr_exporter
from genes.flaresolverr import decide
from genes.flaresolverr.facts import CONTAINER, METRICS_PORT, PORT

__all__ = ["CONTAINER", "GENE", "PORT", "READINESS"]

GENE = Gene(
    name="flaresolverr",
    observe=decide.observe,
    decide=(decide.workload, decide.offer),
    offers=arr_exporter.offers(container=CONTAINER, port=METRICS_PORT),
    containers=(CONTAINER,),
    endpoints=(decide.ENDPOINT,),
)

# On every unit, so Kubernetes sends traffic only to a unit that answers.
READINESS = Gene(name="flaresolverr_readiness", decide=decide.readiness, every_unit=True)
