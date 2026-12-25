# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import json

import ops
import yaml
from conftest import APP, GRAPH_PORT, MODEL, Crowsnest, Member, bound, edge, metrics, slos_of
from ops import testing

FLEET = (
    ("radarr", (edge("download-client", "radarr", "qbittorrent"),)),
    ("qbittorrent", ()),
    ("storage", ()),
)


def join_fleet(crowsnest: Crowsnest) -> list[testing.Relation]:
    return [crowsnest.join(app, *lines) for app, lines in FLEET]


def test_serves_the_graph_of_the_fleet(crowsnest: Crowsnest) -> None:
    fleet = join_fleet(crowsnest)

    state = crowsnest.reconcile(crowsnest.state(*fleet))

    assert crowsnest.edges() == {("charmarr/radarr", "download-client", "charmarr/qbittorrent")}
    assert set(crowsnest.nodes()) == {
        "charmarr/radarr",
        "charmarr/qbittorrent",
        "charmarr/storage",
    }
    assert state.unit_status == ops.ActiveStatus()


def test_the_graph_server_runs_on_its_own_port_and_the_ports_are_open(
    crowsnest: Crowsnest,
) -> None:
    state = crowsnest.reconcile(crowsnest.state())

    assert any(str(GRAPH_PORT) in args for args in crowsnest.processes)
    assert {port.port for port in state.opened_ports} == {GRAPH_PORT, 9099}


def test_a_member_that_does_not_answer_is_offline_and_is_asked_once(
    crowsnest: Crowsnest,
) -> None:
    fleet = join_fleet(crowsnest)
    crowsnest.lose("radarr")

    state = crowsnest.reconcile(crowsnest.state(*fleet))

    assert crowsnest.nodes()["charmarr/radarr"]["title"] == "offline"
    assert crowsnest.members["charmarr/radarr"].polled == 1
    assert state.unit_status == ops.ActiveStatus()


def test_a_member_that_answers_with_an_error_is_offline(crowsnest: Crowsnest) -> None:
    fleet = join_fleet(crowsnest)
    crowsnest.members["charmarr/storage"].status = 503

    crowsnest.reconcile(crowsnest.state(*fleet))

    assert crowsnest.nodes()["charmarr/storage"]["title"] == "offline"


def test_each_hook_asks_each_member_once(crowsnest: Crowsnest) -> None:
    fleet = join_fleet(crowsnest)

    crowsnest.reconcile(crowsnest.state(*fleet))

    assert [member.polled for member in crowsnest.members.values()] == [1, 1, 1]


def test_the_graph_follows_the_fleet(crowsnest: Crowsnest) -> None:
    radarr = crowsnest.join("radarr", bound("download-client", bound=False, required=True))
    state = crowsnest.reconcile(crowsnest.state(radarr))
    assert crowsnest.nodes()["charmarr/radarr"]["detail__missing_required"] == "download-client"

    crowsnest.members["charmarr/radarr"].text = metrics(bound("download-client", bound=True))
    crowsnest.reconcile(state)

    assert crowsnest.nodes()["charmarr/radarr"]["detail__missing_required"] == ""


def test_names_the_members_that_do_not_publish_a_name_by_their_service(
    crowsnest: Crowsnest,
) -> None:
    old = Member("sonarr", text=metrics(edge("media-storage", "sonarr", "storage")))
    crowsnest.members["charmarr/sonarr"] = old

    crowsnest.reconcile(crowsnest.state(old.relation(app_name="", model_name="")))

    assert crowsnest.edges() == {("sonarr", "media-storage", "storage")}


def test_a_fleet_in_two_models(crowsnest: Crowsnest) -> None:
    home = crowsnest.join("plex", edge("media-server", "plex", "seerr"), model="home")
    away = crowsnest.join("seerr", model="away")

    crowsnest.reconcile(crowsnest.state(home, away))

    assert crowsnest.edges() == {("home/plex", "media-server", "away/seerr")}
    assert {node["title"] for node in crowsnest.nodes().values()} == {"home", "away"}


def test_every_unit_serves_the_graph(crowsnest: Crowsnest) -> None:
    fleet = join_fleet(crowsnest)

    state = crowsnest.reconcile(crowsnest.state(*fleet, leader=False))

    assert len(crowsnest.nodes()) == 3
    assert {port.port for port in state.opened_ports} == {GRAPH_PORT, 9099}


def test_a_second_hook_leaves_the_graph_as_it_was(crowsnest: Crowsnest) -> None:
    fleet = join_fleet(crowsnest)
    state = crowsnest.reconcile(crowsnest.state(*fleet))
    first = crowsnest.served()

    crowsnest.reconcile(state)

    assert crowsnest.served() == first


def test_does_not_publish_on_the_crowsnest_relation(crowsnest: Crowsnest) -> None:
    radarr = crowsnest.join("radarr")

    state = crowsnest.reconcile(crowsnest.state(radarr))

    assert state.get_relation(radarr.id).local_app_data == {}


def test_reports_its_own_relations_like_every_other_charm(crowsnest: Crowsnest) -> None:
    sloth = testing.Relation("sloth", remote_app_name="sloth")

    crowsnest.reconcile(crowsnest.state(sloth))

    assert crowsnest.served_metrics() == {
        'charmarr_relation_bound{relation="sloth",role="provides",required="false"}': 1.0,
        'charmarr_relation_edge{relation="sloth",from_app="sloth",to_app="crowsnest"}': 1.0,
    }


def test_publishes_the_slo_catalogue_from_the_leader(crowsnest: Crowsnest) -> None:
    sloth = testing.Relation("sloth", remote_app_name="sloth")

    state = crowsnest.reconcile(crowsnest.state(sloth))

    services = {spec["service"] for spec in slos_of(state, sloth)}
    assert services == {
        "charmarr-availability",
        "charmarr-vpn",
        "charmarr-downloads",
        "charmarr-fulfillment",
    }
    assert state.unit_status == ops.ActiveStatus()


def test_a_follower_publishes_nothing_to_sloth(crowsnest: Crowsnest) -> None:
    sloth = testing.Relation("sloth", remote_app_name="sloth")

    state = crowsnest.reconcile(crowsnest.state(sloth, leader=False))

    assert slos_of(state, sloth) == []
    assert state.unit_status == ops.WaitingStatus("Standby (non-leader)")


def test_a_new_slo_file_joins_the_catalogue(crowsnest: Crowsnest) -> None:
    sloth = testing.Relation("sloth", remote_app_name="sloth")
    extra = yaml.safe_dump(
        {
            "version": "prometheus/v1",
            "service": "charmarr-extra",
            "slos": [
                {
                    "name": "up",
                    "objective": 99,
                    "sli": {"events": {"error_query": "sum(up == 0)", "total_query": "sum(up)"}},
                }
            ],
        }
    )
    (crowsnest.root / "src" / "slos" / "extra.yaml").write_text(extra)

    state = crowsnest.reconcile(crowsnest.state(sloth))

    assert "charmarr-extra" in {spec["service"] for spec in slos_of(state, sloth)}


def test_an_invalid_slo_blocks_the_charm(crowsnest: Crowsnest) -> None:
    sloth = testing.Relation("sloth", remote_app_name="sloth")
    (crowsnest.root / "src" / "slos" / "broken.yaml").write_text("service: only-a-name\n")

    state = crowsnest.reconcile(crowsnest.state(sloth))

    assert isinstance(state.unit_status, ops.BlockedStatus)
    assert state.unit_status.message.startswith("SLO catalog invalid")


def datasource(state: testing.State, relation: testing.Relation) -> dict[str, str]:
    seen = state.get_relation(relation.id)
    published = json.loads(seen.local_app_data["grafana_source_data"])
    return {
        "url": published["extra_fields"]["url"],
        "host": seen.local_unit_data["grafana_source_host"],
    }


def test_the_datasource_points_at_the_kubernetes_service(crowsnest: Crowsnest) -> None:
    grafana = testing.Relation("grafana-source", remote_app_name="grafana")

    state = crowsnest.reconcile(crowsnest.state(grafana))

    service = f"http://{APP}.{MODEL}.svc.cluster.local:{GRAPH_PORT}"
    assert datasource(state, grafana) == {"url": service, "host": service}


def ingress_at(url: str) -> testing.Relation:
    return testing.Relation(
        "ingress",
        remote_app_name="traefik",
        remote_app_data={"ingress": json.dumps({"url": url})},
    )


def test_the_datasource_follows_the_ingress(crowsnest: Crowsnest) -> None:
    grafana = testing.Relation("grafana-source", remote_app_name="grafana")
    state = crowsnest.reconcile(crowsnest.state(grafana))

    ingress = ingress_at("https://crowsnest.example.ts.net/")
    state = crowsnest.run(
        crowsnest.ctx.on.relation_changed(ingress),
        testing.State(
            leader=True,
            model=testing.Model(name=MODEL),
            relations={*state.relations, ingress},
        ),
    )

    assert datasource(state, grafana) == {
        "url": "https://crowsnest.example.ts.net/",
        "host": "https://crowsnest.example.ts.net/",
    }


def test_the_datasource_goes_back_when_the_ingress_is_removed(crowsnest: Crowsnest) -> None:
    grafana = testing.Relation("grafana-source", remote_app_name="grafana")
    ingress = ingress_at("https://crowsnest.example.ts.net/")
    state = crowsnest.reconcile(crowsnest.state(grafana, ingress))

    state = crowsnest.run(crowsnest.ctx.on.relation_broken(ingress), state)

    assert datasource(state, grafana)["url"] == (
        f"http://{APP}.{MODEL}.svc.cluster.local:{GRAPH_PORT}"
    )


def test_asks_the_ingress_for_the_graph_port_at_its_root(crowsnest: Crowsnest) -> None:
    ingress = testing.Relation("ingress", remote_app_name="traefik")

    state = crowsnest.run(crowsnest.ctx.on.relation_changed(ingress), crowsnest.state(ingress))

    asked = state.get_relation(ingress.id).local_app_data
    assert json.loads(asked["port"]) == GRAPH_PORT
    assert json.loads(asked["strip-prefix"]) is True


def test_ships_only_the_generic_host_alert_rules(crowsnest: Crowsnest) -> None:
    prometheus = testing.Relation("metrics-endpoint", remote_app_name="prometheus")

    state = crowsnest.reconcile(crowsnest.state(prometheus))

    published = json.loads(state.get_relation(prometheus.id).local_app_data["alert_rules"])
    alerts = {rule["alert"] for group in published["groups"] for rule in group["rules"]}
    assert alerts == {"HostDown", "HostMetricsMissing"}


def test_ships_the_fleet_dashboard(crowsnest: Crowsnest) -> None:
    grafana = testing.Relation("grafana-dashboard", remote_app_name="grafana")

    state = crowsnest.run(crowsnest.ctx.on.relation_created(grafana), crowsnest.state(grafana))

    assert "dashboards" in state.get_relation(grafana.id).local_app_data
