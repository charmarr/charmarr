# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""SABnzbd: its API key, sabnzbd.ini, service, categories and metrics.

The service depends on `EgressAllowed` from `vpn_client.gene(required=True)`, so SABnzbd never
runs outside the VPN unless the operator turned on unsafe-mode.
"""

from typing import Any

from arrna import Action, Credential, Gene, Need, Offer
from genes.download_clients.facts import DownloadClientRequest
from genes.sabnzbd import decide
from genes.sabnzbd.decide import API_KEY, CONTAINER, EXPORTER, PORT
from genes.sabnzbd.effects import SabConfig, SabIni
from genes.sabnzbd.handlers import sab_config, sab_ini

METRICS = "metrics-endpoint"
DASHBOARDS = "grafana-dashboard"
TOPOLOGY_PORT = 9099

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

    def metrics(charm: Any) -> Any:
        from charms.prometheus_k8s.v0.prometheus_scrape import (  # pyright: ignore[reportMissingImports]
            MetricsEndpointProvider,
        )

        extended = bool(charm.config.get("extended-alert-rules", False))
        return MetricsEndpointProvider(
            charm,
            relation_name=METRICS,
            jobs=[
                {"static_configs": [{"targets": [f"*:{decide.EXPORTER_PORT}"]}]},
                {"static_configs": [{"targets": [f"*:{TOPOLOGY_PORT}"]}]},
            ],
            alert_rules_path=(
                "src/prometheus_alert_rules_extended" if extended else "src/prometheus_alert_rules"
            ),
            # Otherwise the relation stays empty until the next update-status.
            refresh_event=[charm.on[EXPORTER].pebble_ready],
        )

    def dashboards(charm: Any) -> Any:
        from charms.grafana_k8s.v0.grafana_dashboard import (  # pyright: ignore[reportMissingImports]
            GrafanaDashboardProvider,
        )

        return GrafanaDashboardProvider(charm, relation_name=DASHBOARDS)

    return Gene(
        name="sabnzbd_exporter",
        observe=decide.queue,
        decide=(decide.exporter, decide.unsafe_gauge, decide.queue_gauges),
        offers=(
            Offer(endpoint=METRICS, create=metrics, options=("extended-alert-rules",)),
            Offer(endpoint=DASHBOARDS, create=dashboards),
        ),
        containers=(EXPORTER,),
    )
