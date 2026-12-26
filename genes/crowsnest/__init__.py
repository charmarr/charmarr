# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Crowsnest: the fleet view of every Charmarr charm that is related to it.

- `FLEET` asks each related charm for its topology metrics and serves the graph on every unit.
- `SLOS` hands the SLO catalogue to sloth, from the leader.
- `OFFERS` are the scrape target, the dashboard and the Grafana datasource.
"""

from typing import Any

from arrna import Blocked, Desired, Gene, Identity, Need, Offer
from arrna.contract import Endpoints
from arrna.effects import OpenPorts
from genes import topology
from genes.crowsnest import _datasource, _slos, observe
from genes.crowsnest.effects import ServeGraph
from genes.crowsnest.facts import Fleet, SloCatalog
from genes.crowsnest.graph import build_graph
from genes.crowsnest.handlers import serve_graph

GRAPH_PORT = 9098
METRICS = "metrics-endpoint"
DASHBOARDS = "grafana-dashboard"

RELATIONS = (topology.Relation(name=_slos.ENDPOINT, role="provides"),)


def graph(fleet: Fleet) -> Desired:
    return Desired.of(
        ServeGraph(port=GRAPH_PORT, graph=build_graph(fleet.members).model_dump_json())
    )


def own_topology(me: Identity, endpoints: Endpoints) -> Desired:
    """Its own relations as metrics, like every other charm. Not published: it is the reader."""
    ports = Desired.of(OpenPorts(ports=(GRAPH_PORT,)))
    return Desired(effects=(*topology.metrics(RELATIONS, me, endpoints).effects, *ports.effects))


def slos(catalog: SloCatalog) -> Desired:
    if catalog.error:
        return Desired.of(status=Blocked(reason=f"SLO catalog invalid: {catalog.error}"))
    return Desired()


def read_slos(library: _slos.Slos) -> SloCatalog:
    return library.publish()


def _metrics(charm: Any) -> Any:
    from charms.prometheus_k8s.v0.prometheus_scrape import (  # pyright: ignore[reportMissingImports]
        MetricsEndpointProvider,
    )

    jobs = [{"static_configs": [{"targets": [f"*:{topology.PORT}"]}]}]
    return MetricsEndpointProvider(charm, relation_name=METRICS, jobs=jobs)


def _dashboards(charm: Any) -> Any:
    from charms.grafana_k8s.v0.grafana_dashboard import (  # pyright: ignore[reportMissingImports]
        GrafanaDashboardProvider,
    )

    return GrafanaDashboardProvider(charm, relation_name=DASHBOARDS)


FLEET = Gene(
    name="fleet",
    needs=(Need(endpoint=topology.ENDPOINT, model=topology.CrowsnestData),),
    observe=observe.fleet,
    decide=(graph, own_topology),
    handlers={ServeGraph: serve_graph},
    every_unit=True,
)

SLOS = Gene(
    name="slos",
    decide=slos,
    offers=(Offer(endpoint=_slos.ENDPOINT, create=_slos.Slos, read=read_slos),),
)

OFFERS = Gene(
    name="crowsnest_offers",
    offers=(
        Offer(endpoint=METRICS, create=_metrics),
        Offer(endpoint=DASHBOARDS, create=_dashboards),
        Offer(
            endpoint=_datasource.ENDPOINT,
            create=lambda charm: _datasource.datasource(charm, port=GRAPH_PORT),
        ),
    ),
)
