# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The fleet graph, worked out from what each member's topology endpoint said."""

import re
from collections import defaultdict
from collections.abc import Iterable

from pydantic import BaseModel

from genes.crowsnest.facts import Member

_EDGE_LINE = re.compile(r"^charmarr_relation_edge\{([^}]*)\} 1")
_BOUND_LINE = re.compile(r"^charmarr_relation_bound\{([^}]*)\} (\d+)")
_LABEL = re.compile(r'(\w+)="([^"]*)"')
_REMOTE_PROXY = re.compile(r"^remote-[0-9a-f]{32}$")

type RawEdge = tuple[str, str, str, str]


class Node(BaseModel, frozen=True):
    id: str
    mainstat: str
    title: str
    arc__bound: float
    arc__missing: float
    arc__optional: float
    detail__model: str
    detail__missing_required: str
    detail__missing_optional: str


class Edge(BaseModel, frozen=True):
    id: str
    source: str
    target: str
    mainstat: str


class Graph(BaseModel, frozen=True):
    """Nodes and edges in the format of the `nodegraph-api` Grafana plugin."""

    nodes: tuple[Node, ...] = ()
    edges: tuple[Edge, ...] = ()


class _Counts(BaseModel):
    bound: int = 0
    required_unbound: list[str] = []
    optional_unbound: list[str] = []

    @property
    def total(self) -> int:
        return self.bound + len(self.required_unbound) + len(self.optional_unbound)


def build_graph(members: Iterable[Member]) -> Graph:
    """Join the members' metrics into one graph.

    A node is identified by model and app, so apps with one name in two models stay apart. An
    edge names its ends by app only. Each end becomes the node in the model of the member that
    reported the edge, else any node of that name, else a placeholder in the reporter's model.
    A member that did not answer is an `offline` node.
    """
    members = list(members)
    reachable: set[str] = set()
    ids_by_app: dict[str, set[str]] = defaultdict(set)
    meta: dict[str, tuple[str, str]] = {}
    counts: dict[str, _Counts] = defaultdict(_Counts)
    raw: set[RawEdge] = set()

    for member in members:
        member_id = _node_id(member.app, member.model)
        meta[member_id] = (member.app, member.model)
        ids_by_app[member.app].add(member_id)
        if member.metrics is None:
            continue
        reachable.add(member_id)
        for line in member.metrics.splitlines():
            if match := _EDGE_LINE.match(line):
                labels = dict(_LABEL.findall(match.group(1)))
                from_app, to_app = labels.get("from_app"), labels.get("to_app")
                if from_app and to_app and (relation := labels.get("relation")):
                    raw.add((member.model, from_app, relation, to_app))
            elif match := _BOUND_LINE.match(line):
                labels = dict(_LABEL.findall(match.group(1)))
                name = labels.get("relation", "")
                if match.group(2) == "1":
                    counts[member_id].bound += 1
                elif labels.get("required") == "true":
                    counts[member_id].required_unbound.append(name)
                else:
                    counts[member_id].optional_unbound.append(name)

    def resolve(app: str, source_model: str) -> str:
        candidates = ids_by_app.get(app, set())
        same_model = _node_id(app, source_model)
        if same_model in candidates:
            return same_model
        if candidates:
            return min(candidates)
        meta.setdefault(same_model, (app, source_model))
        ids_by_app[app].add(same_model)
        return same_model

    edges = {
        (resolve(from_app, model), relation, resolve(to_app, model))
        for model, from_app, relation, to_app in _without_ghosts(raw)
    }
    node_ids = set(meta) | {end for edge in edges for end in (edge[0], edge[2])}
    show_model = len({model for _, model in meta.values() if model}) > 1

    nodes = []
    for node_id in sorted(node_ids):
        app, model = meta.get(node_id, (node_id, ""))
        node = counts[node_id]
        if node_id not in reachable:
            arcs, title = (0.0, 1.0, 0.0), "offline"
        else:
            arcs, title = _arcs(node), model if show_model else ""
        nodes.append(
            Node(
                id=node_id,
                mainstat=app,
                title=title,
                arc__bound=arcs[0],
                arc__missing=arcs[1],
                arc__optional=arcs[2],
                detail__model=model,
                detail__missing_required=", ".join(sorted(node.required_unbound)),
                detail__missing_optional=", ".join(sorted(node.optional_unbound)),
            )
        )
    return Graph(
        nodes=tuple(nodes),
        edges=tuple(
            Edge(
                id=f"{source}->{relation}->{target}",
                source=source,
                target=target,
                mainstat=relation,
            )
            for source, relation, target in sorted(edges)
        ),
    )


def _node_id(app: str, model: str) -> str:
    return f"{model}/{app}" if model else app


def _arcs(counts: _Counts) -> tuple[float, float, float]:
    """Shares of wired, missing required and missing optional relations.

    They must add up to 1, or Grafana silently drops all but the first arc.
    """
    if counts.total == 0:
        return (1.0, 0.0, 0.0)
    return (
        counts.bound / counts.total,
        len(counts.required_unbound) / counts.total,
        len(counts.optional_unbound) / counts.total,
    )


def _without_ghosts(edges: set[RawEdge]) -> set[RawEdge]:
    """Drop the edges that name a peer by Juju's proxy name, if the peer reported the same one.

    A charm sees its cross-model peer as `remote-<32 hex>`. A peer that is in the fleet reports
    the same relation under its real name, so the proxy would show up as a second, ghost node.
    """
    sources: dict[tuple[str, str], set[str]] = defaultdict(set)
    targets: dict[tuple[str, str], set[str]] = defaultdict(set)
    for _, from_app, relation, to_app in edges:
        if not _REMOTE_PROXY.match(from_app):
            sources[(relation, to_app)].add(from_app)
        if not _REMOTE_PROXY.match(to_app):
            targets[(relation, from_app)].add(to_app)

    def ghost(edge: RawEdge) -> bool:
        _, from_app, relation, to_app = edge
        if _REMOTE_PROXY.match(from_app) and sources[(relation, to_app)]:
            return True
        return bool(_REMOTE_PROXY.match(to_app) and targets[(relation, from_app)])

    return {edge for edge in edges if not ghost(edge)}
