# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The scraparr exporter next to an *arr app, its alerts and dashboards, and queue gauges."""

from typing import Any

from arrna import Desired, Gene, Offer
from genes.arr_app.facts import ArrApi
from genes.arr_exporter import decide
from genes.arr_exporter.facts import Queue

METRICS = "metrics-endpoint"
DASHBOARDS = "grafana-dashboard"
PORT = 7100
TOPOLOGY_PORT = 9099


def gene(*, container: str, prefix: str, app_port: int, queue: bool = True) -> Gene:
    """`prefix` starts scraparr's settings, such as RADARR for RADARR_URL.

    Without `queue`, for an app that downloads nothing, there are no queue gauges.
    """

    # Started once the app answers. Before that it would only fail.
    def exporter(api: ArrApi) -> Desired:
        return decide.exporter(container, prefix, app_port, PORT, api)

    return Gene(
        name="arr_exporter",
        observe=decide.queue if queue else (),
        decide=(exporter, gauges) if queue else exporter,
        offers=offers(container=container, port=PORT),
        containers=(container,),
    )


def offers(*, container: str, port: int) -> tuple[Offer, ...]:
    """The metrics and dashboards endpoints, for an exporter in `container` serving `port`."""

    def metrics(charm: Any) -> Any:
        from charms.prometheus_k8s.v0.prometheus_scrape import (  # pyright: ignore[reportMissingImports]
            MetricsEndpointProvider,
        )

        extended = bool(charm.config.get("extended-alert-rules", False))
        return MetricsEndpointProvider(
            charm,
            relation_name=METRICS,
            jobs=[
                {"static_configs": [{"targets": [f"*:{port}"]}]},
                {"static_configs": [{"targets": [f"*:{TOPOLOGY_PORT}"]}]},
            ],
            alert_rules_path=(
                "src/prometheus_alert_rules_extended" if extended else "src/prometheus_alert_rules"
            ),
            # Otherwise the relation stays empty until the next update-status.
            refresh_event=[charm.on[container].pebble_ready],
        )

    def dashboards(charm: Any) -> Any:
        from charms.grafana_k8s.v0.grafana_dashboard import (  # pyright: ignore[reportMissingImports]
            GrafanaDashboardProvider,
        )

        return GrafanaDashboardProvider(charm, relation_name=DASHBOARDS)

    return (
        Offer(endpoint=METRICS, create=metrics, options=("extended-alert-rules",)),
        Offer(endpoint=DASHBOARDS, create=dashboards),
    )


def gauges(queue: Queue) -> Desired:
    return decide.queue_gauges(queue)
