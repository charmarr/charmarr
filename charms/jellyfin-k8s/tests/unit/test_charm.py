# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""What Jellyfin, the cluster and Juju look like after a hook."""

import os
from dataclasses import replace
from typing import Any

import ops
import pytest
from arrna.handlers import RESTART_KEY
from conftest import (
    MODEL,
    Jellyfin,
    api_key,
    manager,
    published,
    secret_content,
    storage,
)
from ops import testing

INTERNAL_URL = f"http://jellyfin.{MODEL}.svc.cluster.local:8096"
OUTSIDE = testing.BlockedStatus("Jellyfin was set up outside the charm")


def plan(state: testing.State) -> ops.pebble.Plan:
    return state.get_container("jellyfin").plan


def running(state: testing.State) -> bool:
    status = state.get_container("jellyfin").service_statuses.get("jellyfin")
    return status == ops.pebble.ServiceStatus.ACTIVE


def without(state: testing.State, endpoint: str) -> set[testing.RelationBase]:
    return {r for r in state.relations if r.endpoint != endpoint}


def media_server() -> testing.Relation:
    return testing.Relation("media-server", remote_app_name="seerr")


def deploy(jelly: Jellyfin, *relations: testing.RelationBase, **changes: Any) -> testing.State:
    return jelly.reconcile(jelly.state(storage(), *relations, **changes))


def library_names(jelly: Jellyfin) -> dict[str, tuple[str, str]]:
    return {lib["path"]: (lib["name"], lib["type"]) for lib in jelly.jellyfin.libraries}


# --- the app


def test_first_hooks_set_jellyfin_up_and_run_it(jelly: Jellyfin) -> None:
    state = deploy(jelly)

    service = plan(state).services["jellyfin"]
    assert service.command == "/usr/bin/jellyfin --ffmpeg=/usr/lib/jellyfin-ffmpeg/ffmpeg"
    assert (service.user_id, service.group_id) == (os.getuid(), os.getgid())
    assert service.environment["TZ"] == "Etc/UTC"
    assert service.environment["JELLYFIN_CONFIG_DIR"] == "/config"
    assert plan(state).checks["jellyfin-ready"].http == {"url": "http://localhost:8096/health"}
    assert running(state)
    assert 8096 in {port.port for port in state.opened_ports}
    assert state.unit_status == testing.ActiveStatus()


def test_the_user_exists_in_the_image(jelly: Jellyfin) -> None:
    deploy(jelly)

    me = os.getuid()
    assert f"jellyfin:x:{me}:{os.getgid()}:" in (jelly.folders["etc"] / "passwd").read_text()


def test_timezone_follows_the_config(jelly: Jellyfin) -> None:
    state = deploy(jelly, config={"timezone": "Europe/London"})

    assert plan(state).services["jellyfin"].environment["TZ"] == "Europe/London"


def test_the_data_folders_exist(jelly: Jellyfin) -> None:
    deploy(jelly)

    assert all((jelly.folders["config"] / name).is_dir() for name in ("data", "cache", "log"))


def test_config_is_handed_to_the_storage_user(jelly: Jellyfin) -> None:
    other = os.getuid() + 1

    state = jelly.reconcile(jelly.state(storage(puid=other, pgid=other)))

    assert ["chown", "-R", f"{other}:{other}", "/config"] in jelly.commands("jellyfin")
    service = plan(state).services["jellyfin"]
    assert (service.user_id, service.group_id) == (other, other)


def test_a_second_hook_writes_nothing(jelly: Jellyfin) -> None:
    state = deploy(jelly, manager())
    xml, writes = jelly.system_xml.read_text(), list(jelly.jellyfin.writes)
    generation = jelly.kube.statefulset()["metadata"]["generation"]

    jelly.reconcile(state)

    assert jelly.system_xml.read_text() == xml
    assert jelly.jellyfin.writes == writes
    assert jelly.kube.statefulset()["metadata"]["generation"] == generation


def test_waits_for_jellyfin_to_answer(jelly: Jellyfin) -> None:
    jelly.jellyfin.up = False

    state = jelly.reconcile(jelly.state(storage(), manager()))

    assert state.unit_status == testing.WaitingStatus("Waiting for workload")
    assert jelly.jellyfin.writes == []
    assert not jelly.system_xml.exists()


def test_without_storage_it_blocks(jelly: Jellyfin) -> None:
    state = jelly.reconcile(jelly.state())

    assert state.unit_status == testing.BlockedStatus("Waiting for media-storage relation")
    assert not plan(state).services


def test_the_media_volume_is_mounted_in_jellyfin(jelly: Jellyfin) -> None:
    deploy(jelly)

    pod = jelly.kube.pod_spec()
    claim = next(v for v in pod["volumes"] if v["name"] == "charmarr-shared-data")
    assert claim["persistentVolumeClaim"] == {"claimName": "charmarr-shared"}
    mounts = jelly.kube.container("jellyfin")["volumeMounts"]
    assert {"name": "charmarr-shared-data", "mountPath": "/data"} in mounts


# --- native metrics


def test_the_metrics_endpoint_is_turned_on_and_picked_up_by_a_restart(jelly: Jellyfin) -> None:
    state = deploy(jelly)

    xml = jelly.system_xml.read_text()
    assert "<EnableMetrics>true</EnableMetrics>" in xml
    assert "<LogFileRetentionDays>3</LogFileRetentionDays>" in xml
    # Jellyfin reads system.xml only at start, so the service definition follows it.
    assert RESTART_KEY in plan(state).services["jellyfin"].environment


def test_settings_in_system_xml_that_jellyfin_wrote_survive(jelly: Jellyfin) -> None:
    jelly.system_xml.write_text(
        "<ServerConfiguration>\n  <ServerName>mine</ServerName>\n</ServerConfiguration>\n"
    )

    deploy(jelly)

    xml = jelly.system_xml.read_text()
    assert "<ServerName>mine</ServerName>" in xml
    assert xml.count("<EnableMetrics>true</EnableMetrics>") == 1


# --- the startup wizard and the API key


def test_the_charm_runs_the_wizard_with_a_login_it_keeps(jelly: Jellyfin) -> None:
    state = deploy(jelly)

    admin = secret_content(state, "admin-credentials")
    assert admin["username"] == "charmarr"
    assert jelly.jellyfin.completed
    assert jelly.jellyfin.user == (admin["username"], admin["password"])
    assert api_key(state) in jelly.jellyfin.keys
    assert jelly.jellyfin.keys[api_key(state)] == "charmarr"


def test_an_interrupted_wizard_continues_with_the_same_login(jelly: Jellyfin) -> None:
    jelly.jellyfin.fail_on = "/Startup/Complete"
    state = jelly.state(storage())
    for _ in range(4):
        state = jelly.hook(state)

    assert not jelly.jellyfin.completed
    assert state.unit_status.name == "waiting"
    first = secret_content(state, "admin-credentials")
    assert not [s for s in state.secrets if s.label == "api-key"]

    jelly.jellyfin.fail_on = None
    state = jelly.reconcile(state)

    assert secret_content(state, "admin-credentials") == first
    assert jelly.jellyfin.completed
    assert jelly.jellyfin.user == (first["username"], first["password"])
    assert api_key(state) in jelly.jellyfin.keys
    assert state.unit_status == testing.ActiveStatus()


def test_a_wizard_that_finished_before_the_key_was_made_gets_its_key(jelly: Jellyfin) -> None:
    jelly.jellyfin.fail_on = "/Auth/Keys"
    state = jelly.state(storage())
    for _ in range(4):
        state = jelly.hook(state)
    assert jelly.jellyfin.completed
    assert not [s for s in state.secrets if s.label == "api-key"]

    jelly.jellyfin.fail_on = None
    state = jelly.reconcile(state)

    assert api_key(state) in jelly.jellyfin.keys
    assert list(jelly.jellyfin.keys.values()) == ["charmarr"]


def test_a_wizard_a_person_completed_is_left_alone(jelly: Jellyfin) -> None:
    jelly.jellyfin.completed = True
    jelly.jellyfin.user = ("someone", "theirs")
    relation = media_server()

    state = jelly.reconcile(jelly.state(storage(), manager(), relation))

    assert state.unit_status == OUTSIDE
    assert not [s for s in state.secrets if s.label in ("admin-credentials", "api-key")]
    assert jelly.jellyfin.writes == []
    assert jelly.jellyfin.libraries == []
    assert jelly.jellyfin.user == ("someone", "theirs")
    assert running(state)
    assert published(state, relation) == {
        "name": "jellyfin",
        "api_url": INTERNAL_URL,
        "web_url": None,
        "server": "jellyfin",
        "credentials_secret_id": None,
    }


def test_a_key_that_exists_in_jellyfin_is_adopted_not_duplicated(jelly: Jellyfin) -> None:
    jelly.jellyfin.keys["made-earlier"] = "charmarr"

    state = deploy(jelly)

    assert api_key(state) == "made-earlier"
    assert list(jelly.jellyfin.keys) == ["made-earlier"]


def test_the_key_rotation_policy_follows_the_config(jelly: Jellyfin) -> None:
    state = deploy(jelly, config={"api-key-rotation": "monthly"})

    secret = next(s for s in state.secrets if s.label == "api-key")
    assert secret.rotate == ops.SecretRotate.MONTHLY


# --- rotating the key


def test_rotating_makes_a_new_key_and_revokes_the_old_one(jelly: Jellyfin) -> None:
    state = deploy(jelly)
    old = api_key(state)

    state = jelly.run(jelly.ctx.on.action("rotate-api-key"), state)

    assert api_key(state) != old
    assert list(jelly.jellyfin.keys) == [api_key(state)]
    assert jelly.ctx.action_results == {"result": "Done"}
    jelly.reconcile(state)
    assert list(jelly.jellyfin.keys) == [api_key(state)]


def test_rotating_works_after_the_admin_password_changed(jelly: Jellyfin) -> None:
    state = deploy(jelly)
    jelly.jellyfin.set_admin_password("chosen in the UI")
    old = api_key(state)

    state = jelly.run(jelly.ctx.on.action("rotate-api-key"), state)

    assert api_key(state) != old
    assert list(jelly.jellyfin.keys) == [api_key(state)]


def test_libraries_follow_the_rotated_key(jelly: Jellyfin) -> None:
    state = deploy(jelly)
    state = jelly.run(jelly.ctx.on.action("rotate-api-key"), state)

    state = jelly.reconcile(replace(state, relations={*state.relations, manager()}))

    assert library_names(jelly) == {"/data/media/movies": ("Movies", "movies")}


def test_a_failed_rotation_keeps_the_old_key(jelly: Jellyfin) -> None:
    state = deploy(jelly)
    old = api_key(state)
    jelly.jellyfin.up = False

    with pytest.raises(testing.ActionFailed, match="Waiting for workload"):
        jelly.run(jelly.ctx.on.action("rotate-api-key"), state)

    assert list(jelly.jellyfin.keys) == [old]


# --- libraries


def test_each_media_manager_gets_a_library_in_its_folder(jelly: Jellyfin) -> None:
    relations = [
        manager("radarr", folder="/data/media/movies"),
        manager("radarr", "radarr-4k", "/data/media/movies-4k", "4k"),
        manager("sonarr", folder="/data/media/tv"),
        manager("sonarr", "sonarr-anime", "/data/media/anime", "anime"),
    ]

    deploy(jelly, *relations)

    assert library_names(jelly) == {
        "/data/media/movies": ("Movies", "movies"),
        "/data/media/movies-4k": ("Movies (4K)", "movies"),
        "/data/media/tv": ("TV Shows", "tvshows"),
        "/data/media/anime": ("Anime", "tvshows"),
    }


def test_libraries_are_made_once(jelly: Jellyfin) -> None:
    state = deploy(jelly, manager())

    jelly.reconcile(state)
    jelly.reconcile(state)

    assert jelly.jellyfin.locations() == ["/data/media/movies"]


def test_a_library_that_exists_is_left_alone(jelly: Jellyfin) -> None:
    jelly.jellyfin.libraries.append(
        {"name": "My films", "type": "movies", "path": "/data/media/movies"}
    )

    deploy(jelly, manager())

    assert library_names(jelly) == {"/data/media/movies": ("My films", "movies")}


def test_a_new_media_manager_adds_only_its_library(jelly: Jellyfin) -> None:
    state = deploy(jelly, manager())

    jelly.reconcile(replace(state, relations={*state.relations, manager("sonarr", folder="/tv")}))

    assert jelly.jellyfin.locations() == ["/data/media/movies", "/tv"]


def test_removing_a_media_manager_keeps_its_library(jelly: Jellyfin) -> None:
    state = deploy(jelly, manager())

    jelly.reconcile(replace(state, relations=without(state, "media-manager")))

    assert jelly.jellyfin.locations() == ["/data/media/movies"]


# --- what Jellyfin tells related apps


def test_tells_request_managers_how_to_log_in(jelly: Jellyfin) -> None:
    relation = media_server()

    state = deploy(jelly, relation)

    secret = next(s for s in state.secrets if s.label == "admin-credentials")
    assert published(state, relation) == {
        "name": "jellyfin",
        "api_url": INTERNAL_URL,
        "web_url": None,
        "server": "jellyfin",
        "credentials_secret_id": secret.id,
    }
    assert relation.id in secret.remote_grants


def test_says_nothing_until_the_login_exists(jelly: Jellyfin) -> None:
    jelly.jellyfin.up = False
    relation = media_server()

    state = jelly.reconcile(jelly.state(storage(), relation))

    assert "config" not in state.get_relation(relation.id).local_app_data


def test_tells_crowsnest_where_its_topology_is(jelly: Jellyfin) -> None:
    crowsnest = testing.Relation("crowsnest", remote_app_name="crowsnest")

    state = deploy(jelly, crowsnest)

    assert published(state, crowsnest) == {
        "topology_url": f"http://jellyfin.{MODEL}.svc.cluster.local:9099/metrics",
        "app_name": "jellyfin",
        "model_name": MODEL,
    }


def test_relation_metrics_show_what_is_bound(jelly: Jellyfin) -> None:
    deploy(jelly, manager(), media_server())

    metrics = jelly.served_metrics()
    bound = 'charmarr_relation_bound{relation="%s",role="%s",required="%s"} %d'
    assert bound % ("media-storage", "requires", "true", 1) in metrics
    assert bound % ("media-manager", "requires", "false", 1) in metrics
    assert bound % ("media-server", "provides", "false", 1) in metrics


# --- hardware transcoding


def test_the_gpu_is_mounted_while_hardware_transcoding_is_on(jelly: Jellyfin) -> None:
    state = deploy(jelly, config={"hardware-transcoding": True})

    volumes = [v["name"] for v in jelly.kube.pod_spec()["volumes"]]
    assert "dev-dri" in volumes
    mounts = jelly.kube.container("jellyfin")["volumeMounts"]
    assert {"name": "dev-dri", "mountPath": "/dev/dri"} in mounts

    jelly.reconcile(replace(state, config={"hardware-transcoding": False}))

    assert "dev-dri" not in [v["name"] for v in jelly.kube.pod_spec()["volumes"]]
    assert all(m["name"] != "dev-dri" for m in jelly.kube.container("jellyfin")["volumeMounts"])
