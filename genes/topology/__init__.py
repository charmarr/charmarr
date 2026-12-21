# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Which relations are bound, as metrics on every unit, and where crowsnest finds them."""

from typing import Literal

from pydantic import BaseModel

from arrna import Desired, Endpoints, Gene, Identity
from arrna.effects import Metrics, MetricSample, OpenPorts, Publish

ENDPOINT = "crowsnest"
PORT = 9099


class Relation(BaseModel, frozen=True):
    name: str
    role: Literal["requires", "provides"]
    required: bool = False


class CrowsnestData(BaseModel):
    """Fields as in charmarr-lib."""

    topology_url: str
    app_name: str = ""
    model_name: str = ""


def gene(relations: tuple[Relation, ...]) -> Gene:
    def topology(me: Identity, endpoints: Endpoints) -> Desired:
        return metrics(relations, me, endpoints)

    return Gene(
        name="topology", decide=(topology, crowsnest), every_unit=True, endpoints=(ENDPOINT,)
    )


def metrics(relations: tuple[Relation, ...], me: Identity, endpoints: Endpoints) -> Desired:
    bound, edges = [], []
    for relation in relations:
        related = endpoints.related.get(relation.name, ())
        labels = {
            "relation": relation.name,
            "role": relation.role,
            "required": str(relation.required).lower(),
        }
        bound.append(MetricSample(value=1 if related else 0, labels=labels))
        for app in related:
            ends = (app, me.app) if relation.role == "provides" else (me.app, app)
            labels = {"relation": relation.name, "from_app": ends[0], "to_app": ends[1]}
            edges.append(MetricSample(value=1, labels=labels))
    return Desired.of(
        Metrics(
            name="charmarr_relation_bound",
            help="Is the named relation currently bound (1) or unbound (0)",
            samples=tuple(bound),
        ),
        Metrics(
            name="charmarr_relation_edge",
            help="One series per bound (relation, from_app, to_app) peer",
            samples=tuple(edges),
        ),
        OpenPorts(ports=(PORT,)),
    )


def crowsnest(me: Identity) -> Desired:
    values = {
        # Crowsnest polls from inside the cluster. Never publish an outside URL here.
        "topology_url": f"http://{me.service_host}:{PORT}/metrics",
        "app_name": me.app,
        "model_name": me.model,
    }
    return Desired.of(Publish(endpoint=ENDPOINT, model=CrowsnestData, values=values))
