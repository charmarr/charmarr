# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Gluetun: a WireGuard VPN client, with its exporter, alerts and dashboard.

Provides `GatewayNetwork` once its config is valid, and `VpnState`, for `genes.vpn_gateway`.
"""

from typing import Any

from arrna import Gene, Offer
from genes.gluetun import decide, observe
from genes.vpn_gateway.observe import api_server

METRICS = "metrics-endpoint"
DASHBOARDS = "grafana-dashboard"
TOPOLOGY_PORT = 9099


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
        refresh_event=[charm.on[decide.EXPORTER].pebble_ready],
    )


def dashboards(charm: Any) -> Any:
    from charms.grafana_k8s.v0.grafana_dashboard import (  # pyright: ignore[reportMissingImports]
        GrafanaDashboardProvider,
    )

    return GrafanaDashboardProvider(charm, relation_name=DASHBOARDS)


GENE = Gene(
    name="gluetun",
    derive=(decide.config, decide.network),
    observe=(api_server, observe.tunnel),
    decide=(decide.workload, decide.exporter),
    offers=(
        Offer(endpoint=METRICS, create=metrics, options=("extended-alert-rules",)),
        Offer(endpoint=DASHBOARDS, create=dashboards),
    ),
    containers=(decide.CONTAINER, decide.EXPORTER),
)

# On every unit, so Kubernetes never sends clients to a unit that does not run the VPN.
READINESS = Gene(name="gluetun_readiness", decide=decide.readiness, every_unit=True)
