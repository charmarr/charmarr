# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The shared media volume: one claim every Charmarr app mounts, so hardlinks work across apps.

The provider side. Apps mount it with `genes.storage_client`.
"""

from typing import Any

from arrna import Gene, Handler, Offer
from genes.shared_storage import decide, observe
from genes.shared_storage.effects import FreeVolume, ResizeClaim
from genes.shared_storage.handlers import free_volume, resize_claim
from genes.topology import PORT as TOPOLOGY_PORT

METRICS = "metrics-endpoint"
DASHBOARDS = "grafana-dashboard"

VOLUME = Gene(
    name="shared_volume",
    derive=decide.backend,
    observe=observe.volume,
    decide=decide.claim,
    teardown=decide.cleanup,
    handlers={ResizeClaim: Handler(apply=resize_claim), FreeVolume: Handler(apply=free_volume)},
)

PERMISSION_CHECK = Gene(
    name="permission_check",
    observe=observe.check_jobs,
    derive=decide.permission,
    decide=decide.check,
)

PROVIDER = Gene(name="media_storage", decide=decide.publish, endpoints=(decide.ENDPOINT,))


def _metrics(charm: Any) -> Any:
    from charms.prometheus_k8s.v0.prometheus_scrape import (  # pyright: ignore[reportMissingImports]
        MetricsEndpointProvider,
    )

    jobs = [{"static_configs": [{"targets": [f"*:{TOPOLOGY_PORT}"]}]}]
    return MetricsEndpointProvider(charm, relation_name=METRICS, jobs=jobs)


def _dashboards(charm: Any) -> Any:
    from charms.grafana_k8s.v0.grafana_dashboard import (  # pyright: ignore[reportMissingImports]
        GrafanaDashboardProvider,
    )

    return GrafanaDashboardProvider(charm, relation_name=DASHBOARDS)


GAUGES = Gene(
    name="storage_metrics",
    decide=decide.gauges,
    offers=(
        Offer(endpoint=METRICS, create=_metrics),
        Offer(endpoint=DASHBOARDS, create=_dashboards),
    ),
)
