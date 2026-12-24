# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Jellyfin: its first-run setup, API key, service, libraries and native metrics.

The charm runs the startup wizard itself, with an administrator whose login it keeps in a
Juju secret, saved before the wizard runs so an interrupted setup can continue. Jellyfin makes
the API key. If a person ran the wizard first, the charm blocks and manages no libraries.
Libraries come from `genes.media_server.LIBRARIES`.
"""

from arrna import Action, Credential, Gene
from genes import arr_exporter
from genes.jellyfin import decide
from genes.jellyfin.effects import CompleteWizard, SyncLibraries, SystemXml
from genes.jellyfin.facts import ADMIN, API_KEY, CONTAINER, PORT, AdminCredentials, ApiKey
from genes.jellyfin.handlers import complete_wizard, sync_libraries, system_xml

__all__ = ["CONTAINER", "GENE", "PORT", "READINESS"]

GENE = Gene(
    name="jellyfin",
    credentials=(
        Credential(label=ADMIN, fact=AdminCredentials, create=decide.new_admin),
        Credential(label=API_KEY, fact=ApiKey, create=decide.new_key, rotation="api-key-rotation"),
    ),
    observe=(decide.observe_wizard, decide.observe_metrics, decide.observe_api),
    decide=(decide.workload, decide.setup, decide.libraries, decide.offer),
    handlers={
        SystemXml: system_xml,
        CompleteWizard: complete_wizard,
        SyncLibraries: sync_libraries,
    },
    actions=(Action(name="rotate-api-key", rotates=API_KEY),),
    offers=arr_exporter.offers(container=CONTAINER, port=PORT),
    containers=(CONTAINER,),
    storages=("config",),
    endpoints=("media-server",),
)

# On every unit, so Kubernetes sends traffic only to a unit that answers.
READINESS = Gene(name="jellyfin_readiness", decide=decide.readiness, every_unit=True)
