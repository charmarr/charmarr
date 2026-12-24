# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""What SABnzbd, the cluster and Juju look like after a hook."""

import os
from dataclasses import replace

import ops
from conftest import (
    MODEL,
    Sabnzbd,
    api_key,
    ingress,
    manager,
    published,
    storage,
)
from ops import testing

USER_INI = """\
__version__ = 19
[misc]
api_key = old
bandwidth_max = 50M
[servers]
[[news.example.org]]
host = news.example.org
password = hunter2
"""


def layer(state: testing.State, container: str = "sabnzbd") -> ops.pebble.Plan:
    return state.get_container(container).plan


def running(
    sabnzbd: Sabnzbd, *relations: testing.RelationBase, **changes: object
) -> testing.State:
    """Hooks until SABnzbd settles, with storage and with unsafe-mode, so the VPN is not asked."""
    config = {"unsafe-mode": True, **changes.pop("config", {})}  # type: ignore[call-overload]
    return sabnzbd.reconcile(sabnzbd.state(storage(), *relations, config=config, **changes))


# --- the app


def test_first_hook_configures_and_starts_sabnzbd(sabnzbd: Sabnzbd) -> None:
    state = running(sabnzbd)

    key = api_key(state)
    assert key and sabnzbd.setting("api_key") == key
    assert sabnzbd.setting("host") == "0.0.0.0"
    assert sabnzbd.setting("port") == "8080"
    assert sabnzbd.setting("url_base") == "/sabnzbd"
    assert sabnzbd.setting("host_whitelist") == "sabnzbd, localhost"
    service = layer(state).services["sabnzbd"]
    assert service.command == "/lsiopy/bin/python3 /app/sabnzbd/SABnzbd.py -f /config/sabnzbd.ini"
    assert (service.user_id, service.group_id) == (os.getuid(), os.getgid())
    assert {k: service.environment[k] for k in ("HOME", "TZ")} == {
        "HOME": "/config",
        "TZ": "Etc/UTC",
    }
    assert layer(state).checks["sabnzbd-ready"].http == {
        "url": "http://localhost:8080/api?mode=version&output=json"
    }
    assert (
        state.get_container("sabnzbd").service_statuses["sabnzbd"]
        == ops.pebble.ServiceStatus.ACTIVE
    )
    assert {8080, 9099} <= {port.port for port in state.opened_ports}
    assert state.unit_status == testing.ActiveStatus()


def test_the_user_exists_in_the_image(sabnzbd: Sabnzbd) -> None:
    running(sabnzbd)

    me = os.getuid()
    assert f"sab:x:{me}:{os.getgid()}:" in (sabnzbd.folders["etc"] / "passwd").read_text()


def test_config_that_is_the_app_users_is_left_alone(sabnzbd: Sabnzbd) -> None:
    running(sabnzbd)

    assert not [c for c in sabnzbd.commands("sabnzbd") if c[0] == "chown"]


def test_config_is_handed_to_the_app_user(sabnzbd: Sabnzbd) -> None:
    other = os.getuid() + 1

    sabnzbd.reconcile(sabnzbd.state(storage(puid=other, pgid=other), config={"unsafe-mode": True}))

    assert ["chown", "-R", f"{other}:{other}", "/config"] in sabnzbd.commands("sabnzbd")


def test_user_settings_in_the_ini_survive(sabnzbd: Sabnzbd) -> None:
    (sabnzbd.folders["config"] / "sabnzbd.ini").write_text(USER_INI)

    state = running(sabnzbd)

    assert sabnzbd.setting("bandwidth_max") == "50M"
    assert "[servers]\n[[news.example.org]]\nhost = news.example.org\npassword = hunter2" in (
        sabnzbd.ini()
    )
    assert sabnzbd.setting("api_key") == api_key(state)


def test_host_whitelist_adds_the_hosts_of_the_config(sabnzbd: Sabnzbd) -> None:
    running(sabnzbd, config={"host-whitelist": "my.host, other.host"})

    assert sabnzbd.setting("host_whitelist") == "sabnzbd, localhost, my.host, other.host"


def test_a_star_turns_the_host_check_off(sabnzbd: Sabnzbd) -> None:
    running(sabnzbd, config={"host-whitelist": "*"})

    assert sabnzbd.setting("host_whitelist") == "*"


def test_timezone_follows_the_config(sabnzbd: Sabnzbd) -> None:
    state = running(sabnzbd, config={"timezone": "Europe/Berlin"})

    assert layer(state).services["sabnzbd"].environment["TZ"] == "Europe/Berlin"


def test_download_folders_and_a_category_for_each_media_manager(sabnzbd: Sabnzbd) -> None:
    running(sabnzbd, manager("radarr", "radarr-4k"), manager("sonarr"), manager("mystery", "x"))

    assert sabnzbd.sabnzbd.misc == {
        "complete_dir": "/data/usenet/complete",
        "download_dir": "/data/usenet/incomplete",
    }
    assert sabnzbd.sabnzbd.categories == {"radarr-4k": "movies", "sonarr": "tv", "x": "other"}


def test_second_hook_restarts_nothing_and_writes_nothing(sabnzbd: Sabnzbd) -> None:
    state = running(sabnzbd, manager())
    ini, generation = sabnzbd.ini(), sabnzbd.kube.statefulset()["metadata"]["generation"]
    writes = list(sabnzbd.sabnzbd.writes)

    sabnzbd.reconcile(state)

    assert sabnzbd.ini() == ini
    assert sabnzbd.kube.statefulset()["metadata"]["generation"] == generation
    assert sabnzbd.sabnzbd.writes == writes
    assert not [c for c in sabnzbd.commands("sabnzbd")[-1:] if c[0] == "env"]


# --- ingress and URL base


def test_url_base_follows_the_ingress(sabnzbd: Sabnzbd) -> None:
    clients = manager()

    state = running(sabnzbd, ingress(), clients)

    assert sabnzbd.setting("url_base") == "/media-sabnzbd"
    assert published(state, clients)["base_path"] == "/media-sabnzbd"
    exporter = layer(state, "sabnzbd-exporter").services["sabnzbd-exporter"]
    assert exporter.environment["SABNZBD_BASEURLS"] == "http://localhost:8080/media-sabnzbd"


def test_ingress_at_the_root_means_no_url_base(sabnzbd: Sabnzbd) -> None:
    running(sabnzbd, ingress("http://sabnzbd.example.com/"))

    assert sabnzbd.setting("url_base") is None


def test_url_base_change_restarts_sabnzbd(sabnzbd: Sabnzbd) -> None:
    state = running(sabnzbd)
    before = layer(state).services["sabnzbd"].environment

    state = sabnzbd.reconcile(replace(state, relations={*state.relations, ingress()}))

    assert layer(state).services["sabnzbd"].environment != before
    assert state.unit_status == testing.ActiveStatus()


# --- what SABnzbd tells related apps


def test_tells_media_managers_about_itself(sabnzbd: Sabnzbd) -> None:
    clients = manager()

    state = running(sabnzbd, clients)

    secret = next(s for s in state.secrets if s.label == "api-key")
    assert published(state, clients) == {
        "api_url": f"http://sabnzbd.{MODEL}.svc.cluster.local:8080",
        "api_key_secret_id": secret.id,
        "credentials_secret_id": None,
        "client": "sabnzbd",
        "client_type": "usenet",
        "instance_name": "sabnzbd",
        "base_path": "/sabnzbd",
    }
    assert clients.id in secret.remote_grants


def test_tells_crowsnest_where_its_topology_is(sabnzbd: Sabnzbd) -> None:
    crowsnest = testing.Relation("crowsnest", remote_app_name="crowsnest")

    state = running(sabnzbd, crowsnest)

    assert published(state, crowsnest) == {
        "topology_url": f"http://sabnzbd.{MODEL}.svc.cluster.local:9099/metrics",
        "app_name": "sabnzbd",
        "model_name": MODEL,
    }


# --- metrics


def test_exporter_reads_sabnzbd_with_the_key(sabnzbd: Sabnzbd) -> None:
    state = running(sabnzbd)

    service = layer(state, "sabnzbd-exporter").services["sabnzbd-exporter"]
    assert service.command == "python /sabnzbd_exporter.py"
    assert service.environment == {
        "SABNZBD_BASEURLS": "http://localhost:8080/sabnzbd",
        "SABNZBD_APIKEYS": api_key(state),
        "METRICS_PORT": "9387",
    }
    assert layer(state, "sabnzbd-exporter").checks["sabnzbd-exporter-ready"].http == {
        "url": "http://localhost:9387/metrics"
    }


def test_the_queue_and_the_unsafe_mode_are_served_as_metrics(sabnzbd: Sabnzbd) -> None:
    sabnzbd.sabnzbd.slots = [
        {"filename": "Show", "status": "Downloading", "cat": "tv", "mb": "1.5", "mbleft": "0.5"}
    ]

    running(sabnzbd)

    metrics = sabnzbd.served_metrics()
    assert "charmarr_unsafe_mode_enabled 1.0" in metrics
    assert (
        'charmarr_queue_item_size_bytes{title="Show",status="Downloading",category="tv"} 1572864.0'
        in metrics
    )
    assert (
        'charmarr_queue_item_remaining_bytes{title="Show",status="Downloading",category="tv"}'
        " 524288.0" in metrics
    )


def test_relation_metrics_show_what_is_bound(sabnzbd: Sabnzbd) -> None:
    running(sabnzbd, manager())

    metrics = sabnzbd.served_metrics()
    bound = 'charmarr_relation_bound{relation="%s",role="%s",required="%s"} %d'
    assert bound % ("download-client", "provides", "false", 1) in metrics
    assert bound % ("media-storage", "requires", "true", 1) in metrics
    assert bound % ("vpn-gateway", "requires", "false", 0) in metrics


# --- other units and missing pieces


def test_other_units_only_register_the_readiness_check(sabnzbd: Sabnzbd) -> None:
    state = sabnzbd.reconcile(sabnzbd.state(storage(), leader=False))

    assert "sabnzbd-ready" in layer(state).checks
    assert not layer(state).services
    assert not state.secrets
    assert state.unit_status == testing.WaitingStatus("Standby (non-leader)")


def test_scaling_blocks_the_other_units(sabnzbd: Sabnzbd) -> None:
    state = sabnzbd.reconcile(sabnzbd.state(leader=False, planned_units=2))

    assert state.unit_status == testing.BlockedStatus(
        "Scaling not supported - only leader runs workload"
    )


def test_without_pebble_it_waits(sabnzbd: Sabnzbd) -> None:
    state = sabnzbd.reconcile(
        sabnzbd.state(
            storage(),
            containers=sabnzbd.containers(can_connect=False),
            config={"unsafe-mode": True},
        )
    )

    assert state.unit_status == testing.WaitingStatus("Waiting for container sabnzbd")


def test_without_storage_it_blocks_and_starts_nothing(sabnzbd: Sabnzbd) -> None:
    state = sabnzbd.reconcile(sabnzbd.state(config={"unsafe-mode": True}))

    assert state.unit_status == testing.BlockedStatus("Waiting for media-storage relation")
    assert not layer(state).services


def test_waits_for_sabnzbd_to_answer(sabnzbd: Sabnzbd) -> None:
    sabnzbd.sabnzbd.up = False

    state = running(sabnzbd)

    assert state.unit_status == testing.WaitingStatus("Waiting for workload")
