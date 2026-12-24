# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Plex: its service, claim, libraries and the exporter.

Plex is claimed once, with the token from the `claim-token` option. Until it is claimed the
charm waits, and the exporter and the libraries wait too, since both need the server's token.
"""

from arrna import Gene
from genes import arr_exporter
from genes.plex import decide
from genes.plex.decide import EXPORTER_PORT
from genes.plex.effects import ClaimServer, CreateLibrary, InternalUrl
from genes.plex.facts import CONTAINER, EXPORTER, PORT
from genes.plex.handlers import claim, claim_server, create_library, internal_url

__all__ = ["CONTAINER", "EXPORTER", "PORT", "claim_server", "exporter", "gene", "readiness"]


def gene() -> Gene:
    return Gene(
        name="plex",
        observe=(decide.plex_up, decide.preferences),
        derive=(decide.token, decide.api),
        decide=(decide.workload, decide.ports, decide.claim, decide.connections),
        handlers={ClaimServer: claim, InternalUrl: internal_url},
        endpoints=("media-server",),
        containers=(CONTAINER,),
        storages=("config",),
    )


def readiness() -> Gene:
    """The check Kubernetes uses to send traffic, on every unit."""
    return Gene(name="plex_readiness", decide=decide.readiness, every_unit=True)


def libraries() -> Gene:
    """A Plex library for each root folder of the related media managers."""
    return Gene(
        name="plex_libraries",
        observe=decide.sections,
        decide=decide.libraries,
        handlers={CreateLibrary: create_library},
    )


def exporter() -> Gene:
    """The plex-exporter sidecar, once the server has a token, with alert rules and dashboard."""
    return Gene(
        name="plex_exporter",
        decide=decide.exporter,
        offers=arr_exporter.offers(container=EXPORTER, port=EXPORTER_PORT),
        containers=(EXPORTER,),
    )
