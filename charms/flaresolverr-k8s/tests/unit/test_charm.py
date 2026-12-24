# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""What FlareSolverr, the cluster and Juju look like after a hook."""

import ops
from conftest import MODEL, FlareSolverr, published
from ops import testing

URL = f"http://flaresolverr.{MODEL}.svc.cluster.local:8191"


def plan(state: testing.State) -> ops.pebble.Plan:
    return state.get_container("flaresolverr").plan


def running(state: testing.State) -> bool:
    status = state.get_container("flaresolverr").service_statuses.get("flaresolverr")
    return status == ops.pebble.ServiceStatus.ACTIVE


def flaresolverr_relation() -> testing.Relation:
    return testing.Relation("flaresolverr", remote_app_name="prowlarr")


# --- the app


def test_first_hook_runs_flaresolverr_with_its_checks(flare: FlareSolverr) -> None:
    state = flare.run(flare.state())

    service = plan(state).services["flaresolverr"]
    assert service.command == "python -u /app/flaresolverr.py"
    assert service.environment == {
        "LOG_LEVEL": "INFO",
        "BROWSER_TIMEOUT": "60000",
        "TZ": "UTC",
        "PROMETHEUS_ENABLED": "true",
        "PROMETHEUS_PORT": "8192",
    }
    checks = plan(state).checks
    assert checks["flaresolverr-ready"].http == {"url": "http://localhost:8191/health"}
    assert checks["flaresolverr-metrics-ready"].http == {"url": "http://localhost:8192/metrics"}
    assert running(state)
    assert 8191 in {port.port for port in state.opened_ports}
    assert state.unit_status == testing.ActiveStatus()


def test_log_level_and_timeout_follow_the_config(flare: FlareSolverr) -> None:
    state = flare.run(flare.state(config={"log-level": "debug", "timeout": 30000}))

    environment = plan(state).services["flaresolverr"].environment
    assert (environment["LOG_LEVEL"], environment["BROWSER_TIMEOUT"]) == ("DEBUG", "30000")


def test_waits_for_flaresolverr_to_answer(flare: FlareSolverr) -> None:
    flare.api.up = False

    state = flare.run(flare.state())

    assert state.unit_status == testing.WaitingStatus("Waiting for workload")


def test_waits_for_pebble(flare: FlareSolverr) -> None:
    state = flare.run(
        flare.state(containers={testing.Container("flaresolverr", can_connect=False)})
    )

    assert state.unit_status.name == "waiting"


# --- what FlareSolverr tells related apps


def test_tells_prowlarr_where_it_is(flare: FlareSolverr) -> None:
    relation = flaresolverr_relation()

    state = flare.run(flare.state(relation))

    assert published(state, relation) == {"url": URL}


def test_says_nothing_until_flaresolverr_answers(flare: FlareSolverr) -> None:
    flare.api.up = False
    relation = flaresolverr_relation()

    state = flare.run(flare.state(relation))

    assert "config" not in state.get_relation(relation.id).local_app_data


def test_only_the_leader_publishes(flare: FlareSolverr) -> None:
    relation = flaresolverr_relation()

    state = flare.run(flare.state(relation, leader=False))

    assert "config" not in state.get_relation(relation.id).local_app_data


def test_tells_crowsnest_where_its_topology_is(flare: FlareSolverr) -> None:
    crowsnest = testing.Relation("crowsnest", remote_app_name="crowsnest")

    state = flare.run(flare.state(crowsnest))

    assert published(state, crowsnest) == {
        "topology_url": f"http://flaresolverr.{MODEL}.svc.cluster.local:9099/metrics",
        "app_name": "flaresolverr",
        "model_name": MODEL,
    }


def test_relation_metrics_show_what_is_bound(flare: FlareSolverr) -> None:
    flare.run(flare.state(flaresolverr_relation()))

    bound = 'charmarr_relation_bound{relation="flaresolverr",role="provides",required="false"} 1'
    assert bound in flare.served_metrics()


# --- observability


def test_metrics_are_scraped_from_the_native_endpoint_and_the_topology(
    flare: FlareSolverr,
) -> None:
    scrape = testing.Relation("metrics-endpoint", remote_app_name="prometheus")

    state = flare.join(scrape, flare.state(scrape))

    jobs = state.get_relation(scrape.id).local_app_data["scrape_jobs"]
    assert "*:8192" in jobs and "*:9099" in jobs


def test_extended_alert_rules_follow_the_config(flare: FlareSolverr) -> None:
    def alert_rules(**config: bool) -> str:
        scrape = testing.Relation("metrics-endpoint", remote_app_name="prometheus")
        state = flare.join(scrape, flare.state(scrape, config=config))
        return state.get_relation(scrape.id).local_app_data["alert_rules"]

    assert alert_rules() != alert_rules(**{"extended-alert-rules": True})
