# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""What Plex, the cluster and Juju look like after a hook."""

import json
import os
from typing import Any

import ops
from conftest import MODEL, UNCLAIMED, Plex, ingress, manager, published, storage
from fakes import FRESH
from ops import testing

CLAIMED = FRESH.replace("/>", ' PlexOnlineToken="online-0"/>')


def layer(state: testing.State, container: str = "plex") -> ops.pebble.Plan:
    return state.get_container(container).plan


def started(plex: Plex, *relations: testing.RelationBase, **changes: Any) -> testing.State:
    """Hooks until Plex has started, made its Preferences.xml and answered."""
    state = plex.reconcile(plex.state(storage(), *relations, **changes))
    plex.plex.start()
    return plex.reconcile(state)


def claimed(plex: Plex, *relations: testing.RelationBase, **changes: Any) -> testing.State:
    config = {"claim-token": "claim-1", **changes.pop("config", {})}
    return started(plex, *relations, config=config, **changes)


# --- the app


def test_first_hook_starts_plex_as_the_storage_user(plex: Plex) -> None:
    state = plex.reconcile(plex.state(storage()))

    service = layer(state).services["plex"]
    assert service.command == '"/usr/lib/plexmediaserver/Plex Media Server"'
    assert (service.user_id, service.group_id) == (os.getuid(), os.getgid())
    assert service.environment == {
        "HOME": "/config",
        "PLEX_MEDIA_SERVER_APPLICATION_SUPPORT_DIR": "/config/Library/Application Support",
        "TZ": "Etc/UTC",
    }
    assert layer(state).checks["plex-ready"].http == {"url": "http://localhost:32400/identity"}
    assert state.get_container("plex").service_statuses["plex"] == ops.pebble.ServiceStatus.ACTIVE
    assert {32400, 9099} <= {port.port for port in state.opened_ports}
    assert f"plex:x:{os.getuid()}:{os.getgid()}:" in (plex.folders["etc"] / "passwd").read_text()


def test_the_folders_plex_needs_exist_before_it_starts(plex: Plex) -> None:
    plex.reconcile(plex.state(storage()))

    assert (plex.folders["config"] / "Library/Application Support").is_dir()
    assert (plex.folders["run"] / "plex-temp").is_dir()


def test_folders_are_handed_to_the_app_user(plex: Plex) -> None:
    other = os.getuid() + 1

    plex.reconcile(plex.state(storage(puid=other, pgid=other)))

    owned = [c for c in plex.commands("plex") if c[:2] == ["chown", "-R"]]
    assert ["chown", "-R", f"{other}:{other}", "/config"] in owned
    assert ["chown", "-R", f"{other}:{other}", "/run/plex-temp"] in owned


def test_folders_that_are_the_app_users_are_left_alone(plex: Plex) -> None:
    plex.reconcile(plex.state(storage()))

    assert not [c for c in plex.commands("plex") if c[0] == "chown"]


def test_timezone_follows_the_config(plex: Plex) -> None:
    state = plex.reconcile(plex.state(storage(), config={"timezone": "Europe/Berlin"}))

    assert layer(state).services["plex"].environment["TZ"] == "Europe/Berlin"


def test_waits_for_plex_to_answer(plex: Plex) -> None:
    plex.plex.up = False

    state = plex.reconcile(plex.state(storage(), config={"claim-token": "claim-1"}))

    assert state.unit_status == testing.WaitingStatus("Waiting for workload")
    assert plex.plex_tv.exchanged == []


# --- claiming


def test_without_a_claim_token_it_waits_for_one(plex: Plex) -> None:
    state = started(plex)

    assert state.unit_status == testing.WaitingStatus(UNCLAIMED)
    assert plex.plex_tv.exchanged == []
    assert "PlexOnlineToken" not in plex.plex.preferences()


def test_the_claim_token_is_exchanged_for_the_servers_token(plex: Plex) -> None:
    state = claimed(plex)

    assert 'PlexOnlineToken="online-1"' in plex.plex.preferences()
    assert plex.plex_tv.exchanged == ["claim-1"]
    assert state.unit_status == testing.ActiveStatus()
    assert "claim-1" not in str(layer(state).services["plex"])


def test_a_claim_token_waits_until_plex_has_made_its_identity(plex: Plex) -> None:
    state = plex.reconcile(plex.state(storage(), config={"claim-token": "claim-1"}))

    assert plex.plex_tv.exchanged == []
    assert state.unit_status == testing.WaitingStatus("Claiming server")


def test_a_claim_token_that_plex_tv_refuses_leaves_the_server_unclaimed(plex: Plex) -> None:
    state = claimed(plex, config={"claim-token": "wrong"})

    assert "PlexOnlineToken" not in plex.plex.preferences()
    assert state.unit_status == testing.WaitingStatus("Claiming server")


def test_a_claimed_server_ignores_the_claim_token(plex: Plex) -> None:
    plex.plex.start(CLAIMED)

    state = plex.reconcile(plex.state(storage(), config={"claim-token": "claim-1"}))

    assert plex.plex_tv.exchanged == []
    assert 'PlexOnlineToken="online-0"' in plex.plex.preferences()
    assert state.unit_status == testing.ActiveStatus()


def test_a_second_hook_claims_nothing_again(plex: Plex) -> None:
    state = claimed(plex)

    plex.reconcile(state)

    assert plex.plex_tv.exchanged == ["claim-1"]


# --- Plex's own connections


def test_the_internal_url_is_added_to_plexs_connections(plex: Plex) -> None:
    started(plex)

    url = f"http://plex.{MODEL}.svc.cluster.local:32400"
    assert f'customConnections="{url}"' in plex.plex.preferences()


def test_connections_the_user_set_are_kept(plex: Plex) -> None:
    plex.plex.start(FRESH.replace("/>", ' customConnections="https://plex.example.com:443"/>'))

    state = plex.reconcile(plex.state(storage()))

    url = f"http://plex.{MODEL}.svc.cluster.local:32400"
    assert f'customConnections="https://plex.example.com:443,{url}"' in plex.plex.preferences()
    assert state.unit_status == testing.WaitingStatus(UNCLAIMED)


def test_the_internal_url_is_not_added_twice(plex: Plex) -> None:
    state = started(plex)
    before = plex.plex.preferences()

    plex.reconcile(state)

    assert plex.plex.preferences() == before


def test_preferences_stay_with_their_owner_and_out_of_reach_of_others(plex: Plex) -> None:
    claimed(plex)

    path = plex.folders["config"] / "Library/Application Support/Plex Media Server/Preferences.xml"
    assert path.stat().st_mode & 0o777 == 0o600


# --- libraries


def test_a_library_for_each_root_folder_of_the_media_managers(plex: Plex) -> None:
    claimed(
        plex,
        manager("radarr", folders=("/data/media/movies",)),
        manager("radarr", "radarr-4k", ("/data/media/movies-4k",), "4k"),
        manager("radarr", "radarr-anime", ("/data/media/anime-movies",), "anime"),
        manager("sonarr", folders=("/data/media/tv",)),
        manager("sonarr", "sonarr-anime", ("/data/media/anime",), "anime"),
    )

    made = {(c["name"], c["type"], c["location"]) for c in plex.plex.created}
    assert made == {
        ("Movies", "movie", "/data/media/movies"),
        ("Movies (4K)", "movie", "/data/media/movies-4k"),
        ("Anime Movies", "movie", "/data/media/anime-movies"),
        ("TV Shows", "show", "/data/media/tv"),
        ("Anime", "show", "/data/media/anime"),
    }


def test_new_libraries_use_the_plex_agents_in_english(plex: Plex) -> None:
    claimed(plex, manager("radarr"), manager("sonarr", folders=("/data/media/tv",)))

    by_type = {c["type"]: c for c in plex.plex.created}
    assert by_type["movie"]["agent"] == "tv.plex.agents.movie"
    assert by_type["movie"]["scanner"] == "Plex Movie"
    assert by_type["show"]["agent"] == "tv.plex.agents.series"
    assert by_type["show"]["scanner"] == "Plex TV Series"
    assert by_type["movie"]["language"] == "en-US"


def test_a_folder_with_a_library_gets_no_second_one(plex: Plex) -> None:
    plex.plex.sections = [{"name": "My films", "type": "movie", "location": "/data/media/movies"}]

    claimed(plex, manager("radarr"), manager("radarr", "radarr-copy"))

    assert plex.plex.created == []


def test_two_media_managers_on_one_folder_make_one_library(plex: Plex) -> None:
    claimed(plex, manager("radarr"), manager("radarr", "radarr-two"))

    assert len(plex.plex.created) == 1


def test_a_second_hook_creates_no_library_again(plex: Plex) -> None:
    state = claimed(plex, manager("radarr"))

    plex.reconcile(state)

    assert len(plex.plex.created) == 1


def test_libraries_wait_for_the_claim(plex: Plex) -> None:
    started(plex, manager("radarr"))

    assert plex.plex.created == []


# --- what Plex tells related apps


def test_tells_request_managers_where_plex_is(plex: Plex) -> None:
    server = testing.Relation("media-server", remote_app_name="seerr")

    state = started(plex, server)

    assert published(state, server) == {
        "name": "plex",
        "api_url": f"http://plex.{MODEL}.svc.cluster.local:32400",
        "web_url": None,
        "server": "plex",
        "credentials_secret_id": None,
    }


def test_tells_crowsnest_where_its_topology_is(plex: Plex) -> None:
    crowsnest = testing.Relation("crowsnest", remote_app_name="crowsnest")

    state = started(plex, crowsnest)

    assert published(state, crowsnest) == {
        "topology_url": f"http://plex.{MODEL}.svc.cluster.local:9099/metrics",
        "app_name": "plex",
        "model_name": MODEL,
    }


# --- ingress


def test_plex_is_served_at_the_root_of_its_ingress(plex: Plex) -> None:
    route = ingress()
    state = started(plex, route)

    state = plex.run(plex.ctx.on.relation_changed(route), state)

    sent = state.get_relation(route.id).local_app_data
    assert json.loads(sent["port"]) == 32400
    assert json.loads(sent["strip-prefix"]) is True
    assert state.unit_status == testing.WaitingStatus(UNCLAIMED)


# --- hardware transcoding


def test_hardware_transcoding_gives_plex_the_gpu(plex: Plex) -> None:
    plex.reconcile(plex.state(storage(), config={"hardware-transcoding": True}))

    volume = next(v for v in plex.kube.pod_spec()["volumes"] if v["name"] == "dev-dri")
    assert volume["hostPath"] == {"path": "/dev/dri"}
    mounts = (plex.kube.container("plex") or {})["volumeMounts"]
    assert {"name": "dev-dri", "mountPath": "/dev/dri"} in mounts


def test_turning_hardware_transcoding_off_takes_the_gpu_away(plex: Plex) -> None:
    state = plex.reconcile(plex.state(storage(), config={"hardware-transcoding": True}))
    options = {"hardware-transcoding": False}

    plex.reconcile(testing.State(**{**state.__dict__, "config": options}))

    assert "dev-dri" not in [v["name"] for v in plex.kube.pod_spec().get("volumes", [])]
    assert "dev-dri" not in [
        m["name"] for m in (plex.kube.container("plex") or {}).get("volumeMounts", [])
    ]


# --- metrics


def test_the_exporter_starts_once_the_server_has_its_token(plex: Plex) -> None:
    before = started(plex)
    assert not layer(before, "plex-exporter").services

    state = claimed(plex)

    service = layer(state, "plex-exporter").services["plex-exporter"]
    assert service.command == "bundle exec puma -b tcp://0.0.0.0:9594"
    assert service.working_dir == "/srv"
    assert service.environment == {
        "PLEX_ADDR": "http://localhost:32400",
        "PLEX_TOKEN": "online-1",
        "PORT": "9594",
    }
    assert layer(state, "plex-exporter").checks["plex-exporter-ready"].http == {
        "url": "http://localhost:9594/metrics"
    }


def test_relation_metrics_show_what_is_bound(plex: Plex) -> None:
    started(plex, manager())

    metrics = plex.served_metrics()
    bound = 'charmarr_relation_bound{relation="%s",role="%s",required="%s"} %d'
    assert bound % ("media-storage", "requires", "true", 1) in metrics
    assert bound % ("media-manager", "requires", "false", 1) in metrics
    assert bound % ("media-server", "provides", "false", 0) in metrics


# --- nothing changes without a reason


def test_a_second_hook_restarts_nothing_and_writes_nothing(plex: Plex) -> None:
    state = claimed(plex, manager("radarr"))
    generation = plex.kube.statefulset()["metadata"]["generation"]
    preferences, created = plex.plex.preferences(), list(plex.plex.created)

    plex.reconcile(state)

    assert plex.kube.statefulset()["metadata"]["generation"] == generation
    assert plex.plex.preferences() == preferences
    assert plex.plex.created == created


# --- other units and missing pieces


def test_other_units_only_register_the_readiness_check(plex: Plex) -> None:
    state = plex.reconcile(plex.state(storage(), leader=False))

    assert "plex-ready" in layer(state).checks
    assert not layer(state).services
    assert state.unit_status == testing.WaitingStatus("Standby (non-leader)")


def test_scaling_blocks_the_other_units(plex: Plex) -> None:
    state = plex.reconcile(plex.state(leader=False, planned_units=2))

    assert state.unit_status == testing.BlockedStatus(
        "Scaling not supported - only leader runs workload"
    )


def test_without_pebble_it_waits(plex: Plex) -> None:
    state = plex.reconcile(plex.state(storage(), containers=plex.containers(can_connect=False)))

    assert state.unit_status == testing.WaitingStatus("Waiting for container plex")


def test_without_storage_it_blocks_and_starts_nothing(plex: Plex) -> None:
    state = plex.reconcile(plex.state())

    assert state.unit_status == testing.BlockedStatus("Waiting for media-storage relation")
    assert not layer(state).services
