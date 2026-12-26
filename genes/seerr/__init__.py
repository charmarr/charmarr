# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Seerr: its API key, setup, service and the media managers it requests from.

Seerr makes its first API key when it starts, and the charm adopts it. From then on Juju owns
the key and puts it back in settings.json if it differs. Setup against Jellyfin needs nobody:
the Seerr administrator is the Jellyfin administrator, whose login Jellyfin shares. Setup
against Plex stays with a person. Seerr cannot be set up against another media server later.
"""

from typing import Any

from arrna import Action, Credential, Gene, Need, Offer
from genes.media_manager.facts import MediaManagerData
from genes.media_server.facts import MediaServerData
from genes.seerr import decide
from genes.seerr.effects import ManagerServers, SettingsJson, SetUpWithJellyfin
from genes.seerr.facts import API_KEY, CONFIG, CONTAINER, GID, PORT, SERVICE, SETTINGS_JSON, UID
from genes.seerr.handlers import manager_servers, set_up_with_jellyfin, settings_json
from genes.topology import PORT as TOPOLOGY_PORT

__all__ = [
    "CONFIG",
    "CONTAINER",
    "GENE",
    "GID",
    "PORT",
    "READINESS",
    "SERVICE",
    "SETTINGS_JSON",
    "UID",
]

METRICS = "metrics-endpoint"


def metrics(charm: Any) -> Any:
    from charms.prometheus_k8s.v0.prometheus_scrape import (  # pyright: ignore[reportMissingImports]
        MetricsEndpointProvider,
    )

    return MetricsEndpointProvider(
        charm,
        relation_name=METRICS,
        jobs=[{"static_configs": [{"targets": [f"*:{TOPOLOGY_PORT}"]}]}],
        # Otherwise the relation stays empty until the next update-status.
        refresh_event=[charm.on[CONTAINER].pebble_ready],
    )


GENE = Gene(
    name="seerr",
    needs=(
        Need(
            endpoint=decide.MEDIA_MANAGERS,
            model=MediaManagerData,
            secrets=("api_key_secret_id",),
        ),
        Need(
            endpoint="media-server",
            model=MediaServerData,
            secrets=("credentials_secret_id",),
        ),
    ),
    credentials=(
        Credential(
            label=API_KEY,
            fact=decide.ApiKey,
            create=decide.new_key,
            rotation="api-key-rotation",
        ),
    ),
    observe=(decide.observe_setup, decide.observe_jellyfin, decide.observe_requests),
    derive=(decide.api, decide.compatible),
    decide=(
        decide.workload,
        decide.offer,
        decide.status,
        decide.bootstrap,
        decide.managers,
        decide.requests,
    ),
    handlers={
        SettingsJson: settings_json,
        SetUpWithJellyfin: set_up_with_jellyfin,
        ManagerServers: manager_servers,
    },
    actions=(Action(name="rotate-api-key", rotates=API_KEY),),
    offers=(Offer(endpoint=METRICS, create=metrics),),
    containers=(CONTAINER,),
    storages=("config",),
)

# On every unit, so Kubernetes sends traffic only to a unit that answers.
READINESS = Gene(name="seerr_readiness", decide=decide.readiness, every_unit=True)
