# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""SABnzbd: its API key, sabnzbd.ini, service, categories and metrics.

The service depends on `EgressAllowed` from `vpn_client.gene(required=True)`, so SABnzbd never
runs outside the VPN unless the operator turned on unsafe-mode.
"""

from arrna import Action, Credential, Gene, Need
from genes import arr_exporter
from genes.download_clients.facts import DownloadClientRequest
from genes.sabnzbd import decide
from genes.sabnzbd.decide import API_KEY, CONTAINER, EXPORTER, PORT
from genes.sabnzbd.effects import SabConfig, SabIni
from genes.sabnzbd.handlers import sab_config, sab_ini

__all__ = ["API_KEY", "CONTAINER", "PORT", "exporter", "gene", "readiness"]


def gene() -> Gene:
    return Gene(
        name="sabnzbd",
        needs=(Need(endpoint="download-client", model=DownloadClientRequest),),
        credentials=(
            Credential(
                label=API_KEY,
                fact=decide.SabKey,
                create=decide.new_key,
                rotation="credential-rotation",
            ),
        ),
        observe=decide.sab_api,
        decide=(decide.workload, decide.ports, decide.configure),
        handlers={SabIni: sab_ini, SabConfig: sab_config},
        actions=(Action(name="rotate-api-key", rotates=API_KEY),),
        containers=(CONTAINER,),
        storages=("config",),
    )


def readiness() -> Gene:
    """The check Kubernetes uses to send traffic, on every unit."""
    return Gene(name="sabnzbd_readiness", decide=decide.readiness, every_unit=True)


def exporter() -> Gene:
    """The sabnzbd-exporter sidecar, alert rules and dashboard, and the queue gauges."""

    return Gene(
        name="sabnzbd_exporter",
        observe=decide.queue,
        decide=(decide.exporter, decide.queue_gauges),
        offers=arr_exporter.offers(container=EXPORTER, port=decide.EXPORTER_PORT),
        containers=(EXPORTER,),
    )
