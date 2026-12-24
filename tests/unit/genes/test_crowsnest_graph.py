# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from genes.crowsnest.facts import Member
from genes.crowsnest.graph import Graph, build_graph


def bound(relation: str, *, bound: bool, required: bool = False) -> str:
    return (
        f'charmarr_relation_bound{{relation="{relation}",role="requires",'
        f'required="{str(required).lower()}"}} {int(bound)}'
    )


def edge(relation: str, from_app: str, to_app: str) -> str:
    return (
        f'charmarr_relation_edge{{relation="{relation}",from_app="{from_app}",'
        f'to_app="{to_app}"}} 1'
    )


def metrics(*lines: str) -> str:
    return "\n".join(lines) + "\n"


def member(app: str, *lines: str, model: str = "charmarr", up: bool = True) -> Member:
    return Member(app=app, model=model, metrics=metrics(*lines) if up else None)


def nodes(graph: Graph) -> dict[str, dict[str, object]]:
    return {node.id: node.model_dump() for node in graph.nodes}


def edges(graph: Graph) -> set[tuple[str, str, str]]:
    return {(e.source, e.mainstat, e.target) for e in graph.edges}


def test_a_charm_reports_its_edges_and_bound_relations() -> None:
    graph = build_graph(
        [
            member(
                "radarr",
                bound("download-client", bound=True, required=True),
                bound("vpn-gateway", bound=False),
                edge("download-client", "radarr", "qbittorrent"),
                edge("media-storage", "radarr", "storage"),
            ),
            member("qbittorrent"),
            member("storage"),
        ]
    )

    assert edges(graph) == {
        ("charmarr/radarr", "download-client", "charmarr/qbittorrent"),
        ("charmarr/radarr", "media-storage", "charmarr/storage"),
    }
    assert set(nodes(graph)) == {"charmarr/radarr", "charmarr/qbittorrent", "charmarr/storage"}
    assert next(e.id for e in graph.edges) == (
        "charmarr/radarr->download-client->charmarr/qbittorrent"
    )


def test_the_arcs_of_a_node_add_up_to_one() -> None:
    graph = build_graph(
        [
            member(
                "radarr",
                bound("a", bound=True),
                bound("b", bound=False, required=True),
                bound("c", bound=False),
                bound("d", bound=False),
            )
        ]
    )

    node = nodes(graph)["charmarr/radarr"]

    assert (node["arc__bound"], node["arc__missing"], node["arc__optional"]) == (0.25, 0.25, 0.5)
    assert node["detail__missing_required"] == "b"
    assert node["detail__missing_optional"] == "c, d"


def test_a_charm_without_relations_is_all_wired() -> None:
    node = nodes(build_graph([member("storage")]))["charmarr/storage"]

    assert (node["arc__bound"], node["arc__missing"], node["arc__optional"]) == (1.0, 0.0, 0.0)


def test_a_charm_that_does_not_answer_is_an_offline_node_without_edges() -> None:
    graph = build_graph([member("radarr", up=False), member("qbittorrent", up=False)])

    assert graph.edges == ()
    for node in nodes(graph).values():
        assert node["title"] == "offline"
        assert (node["arc__bound"], node["arc__missing"], node["arc__optional"]) == (0, 1, 0)


def test_an_edge_to_a_charm_outside_the_fleet_gets_a_placeholder_node() -> None:
    graph = build_graph([member("radarr", edge("media-storage", "radarr", "storage"))])

    assert edges(graph) == {("charmarr/radarr", "media-storage", "charmarr/storage")}
    assert nodes(graph)["charmarr/storage"]["title"] == "offline"


def test_apps_with_one_name_in_two_models_stay_apart() -> None:
    graph = build_graph(
        [
            member("plex", edge("media-server", "plex", "seerr"), model="home"),
            member("plex", edge("media-server", "plex", "seerr"), model="away"),
            member("seerr", model="home"),
            member("seerr", model="away"),
        ]
    )

    assert edges(graph) == {
        ("home/plex", "media-server", "home/seerr"),
        ("away/plex", "media-server", "away/seerr"),
    }
    assert {node["title"] for node in nodes(graph).values()} == {"home", "away"}


def test_a_single_model_needs_no_model_title() -> None:
    graph = build_graph([member("radarr"), member("sonarr")])

    assert {node["title"] for node in nodes(graph).values()} == {""}


def test_an_edge_to_a_peer_in_another_model_goes_to_the_model_that_has_it() -> None:
    graph = build_graph(
        [
            member("seerr", edge("media-manager", "seerr", "radarr"), model="home"),
            member("radarr", model="away"),
        ]
    )

    assert edges(graph) == {("home/seerr", "media-manager", "away/radarr")}


def test_an_edge_to_a_name_in_several_other_models_goes_to_the_first_of_them() -> None:
    graph = build_graph(
        [
            member("seerr", edge("media-manager", "seerr", "radarr"), model="home"),
            member("radarr", model="west"),
            member("radarr", model="away"),
        ]
    )

    assert edges(graph) == {("home/seerr", "media-manager", "away/radarr")}


def test_a_proxy_name_that_the_peer_also_reports_does_not_become_a_ghost() -> None:
    ghost = "remote-544ffced2a034c8e8f43edda783ffa53"
    graph = build_graph(
        [
            member("radarr-anime", edge("media-manager", ghost, "radarr-anime")),
            member("seerr", edge("media-manager", "seerr", "radarr-anime"), model="away"),
        ]
    )

    assert not any("remote-" in node_id for node_id in nodes(graph))
    assert {source for source, _, _ in edges(graph)} == {"away/seerr"}


def test_a_proxy_name_with_no_other_report_is_kept() -> None:
    ghost = "remote-544ffced2a034c8e8f43edda783ffa53"

    graph = build_graph([member("radarr", edge("media-manager", ghost, "radarr"))])

    assert edges(graph) == {(f"charmarr/{ghost}", "media-manager", "charmarr/radarr")}


def test_no_members_make_an_empty_graph() -> None:
    assert build_graph([]) == Graph()


def test_the_order_of_the_members_does_not_matter() -> None:
    members = [
        member("radarr", edge("media-storage", "radarr", "storage"), bound("a", bound=False)),
        member("storage"),
        member("sonarr", edge("media-storage", "sonarr", "storage")),
    ]

    assert build_graph(members) == build_graph(reversed(members))
