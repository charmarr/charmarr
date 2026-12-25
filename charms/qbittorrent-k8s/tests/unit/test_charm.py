# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""What qBittorrent, the cluster and Juju look like after a hook."""

import os
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

import ops
import pytest
from conftest import MODEL, QBittorrent, login, manager, published, storage, vpn
from genes.qbittorrent.config import generate_hash, password_matches
from ops import testing

BLOCKED = "Waiting for vpn-gateway relation (or set unsafe-mode=true)"
INTERNAL_URL = f"http://qbittorrent.{MODEL}.svc.cluster.local:8080"


def plan(state: testing.State, container: str = "qbittorrent") -> ops.pebble.Plan:
    return state.get_container(container).plan


def running(state: testing.State) -> bool:
    status = state.get_container("qbittorrent").service_statuses.get("qbittorrent")
    return status == ops.pebble.ServiceStatus.ACTIVE


def without(state: testing.State, endpoint: str) -> set[testing.RelationBase]:
    return {r for r in state.relations if r.endpoint != endpoint}


def open_state(qbit: QBittorrent, *relations: testing.RelationBase, **changes: Any) -> Any:
    """Without a VPN, which the operator allowed."""
    config = {"unsafe-mode": True, **changes.pop("config", {})}
    return qbit.state(storage(), *relations, config=config, **changes)


def stored_password_is(qbit: QBittorrent, state: testing.State) -> bool:
    return password_matches(qbit.conf.read_text(), login(state)["password"])


# --- the app


def test_first_hook_configures_and_starts_qbittorrent(qbit: QBittorrent) -> None:
    state = qbit.reconcile(open_state(qbit))

    assert login(state)["username"] == "charmarr"
    assert stored_password_is(qbit, state)
    conf = qbit.conf.read_text()
    assert "[WebUI]\n" in conf
    assert "\nUsername=charmarr\n" in conf
    assert "\nLocalHostAuth=false\n" in conf
    service = plan(state).services["qbittorrent"]
    assert service.command == "/app/qbittorrent-nox --profile=/config"
    assert (service.user_id, service.group_id) == (os.getuid(), os.getgid())
    assert service.environment == {"HOME": "/config", "TZ": "Etc/UTC"}
    assert plan(state).checks["qbittorrent-ready"].http == {
        "url": "http://localhost:8080/api/v2/app/version"
    }
    assert running(state)
    assert 8080 in {port.port for port in state.opened_ports}
    assert state.unit_status == testing.ActiveStatus()


def test_the_user_exists_in_the_image(qbit: QBittorrent) -> None:
    qbit.reconcile(open_state(qbit))

    me = os.getuid()
    assert f"qbt:x:{me}:{os.getgid()}:" in (qbit.folders["etc"] / "passwd").read_text()


def test_timezone_follows_the_config(qbit: QBittorrent) -> None:
    state = qbit.reconcile(open_state(qbit, config={"timezone": "Europe/London"}))

    assert plan(state).services["qbittorrent"].environment["TZ"] == "Europe/London"


def test_config_that_is_the_app_users_is_left_alone(qbit: QBittorrent) -> None:
    qbit.reconcile(open_state(qbit))

    assert not [c for c in qbit.commands("qbittorrent") if c[0] == "chown"]


def test_config_is_handed_to_the_storage_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = os.getuid() + 1
    qbit = QBittorrent(tmp_path, monkeypatch)

    state = qbit.state(storage(puid=other, pgid=other), config={"unsafe-mode": True})
    state = qbit.reconcile(state)

    assert ["chown", "-R", f"{other}:{other}", "/config"] in qbit.commands("qbittorrent")
    service = plan(state).services["qbittorrent"]
    assert (service.user_id, service.group_id) == (other, other)


def test_settings_in_the_config_survive(qbit: QBittorrent) -> None:
    qbit.conf.parent.mkdir(parents=True)
    qbit.conf.write_text(
        "[BitTorrent]\nSession\\Port=51413\n\n[Preferences]\nWebUI\\LocalHostAuth=true\n"
        "Downloads\\SavePath=/mine\n"
    )

    qbit.reconcile(open_state(qbit))

    conf = qbit.conf.read_text()
    assert "Session\\Port=51413" in conf
    assert "Downloads\\SavePath=/mine" in conf
    assert "\nLocalHostAuth=false\n" in conf
    assert "WebUI\\LocalHostAuth" not in conf


def test_a_second_hook_writes_nothing(qbit: QBittorrent) -> None:
    relation = manager()
    state = qbit.reconcile(open_state(qbit, relation))
    conf, generation = (
        qbit.conf.read_text(),
        qbit.kube.statefulset()["metadata"]["generation"],
    )
    writes = list(qbit.qbittorrent.writes)

    qbit.reconcile(state)

    assert qbit.conf.read_text() == conf
    assert qbit.kube.statefulset()["metadata"]["generation"] == generation
    assert qbit.qbittorrent.writes == writes


def test_a_hash_the_app_wrote_itself_is_not_replaced(qbit: QBittorrent) -> None:
    state = qbit.reconcile(open_state(qbit))
    # qBittorrent quotes the value and adds settings of its own when it writes the file.
    stored = (
        qbit.conf.read_text()
        .replace("Password_PBKDF2=@", 'Password_PBKDF2="@')
        .replace(")\n", ')"\n', 1)
    )
    qbit.conf.write_text(stored + "\n[Network]\nCookies=@Invalid()\n")
    before = qbit.conf.read_text()

    state = qbit.reconcile(state)

    assert qbit.conf.read_text() == before
    assert qbit.qbittorrent.password_changes == 0


def test_a_login_in_the_old_place_moves_to_webui_without_changing_it(qbit: QBittorrent) -> None:
    state = qbit.reconcile(open_state(qbit))
    hashed = generate_hash(login(state)["password"])
    qbit.conf.write_text(
        f"[Preferences]\nWebUI\\Username=charmarr\nWebUI\\Password_PBKDF2={hashed}\n"
    )

    state = qbit.reconcile(state)

    conf = qbit.conf.read_text()
    in_webui = rf"^\[WebUI\]\n(?:(?!\[).*\n)*Password_PBKDF2={re.escape(hashed)}$"
    assert re.search(in_webui, conf, re.MULTILINE)
    assert "WebUI\\Password_PBKDF2" not in conf
    assert qbit.qbittorrent.password_changes == 0
    writes = list(qbit.qbittorrent.writes)

    qbit.reconcile(state)

    assert qbit.conf.read_text() == conf
    assert qbit.qbittorrent.writes == writes


def test_a_wrong_hash_is_replaced_before_the_app_runs(qbit: QBittorrent) -> None:
    qbit.conf.parent.mkdir(parents=True)
    qbit.conf.write_text('[Preferences]\nWebUI\\Password_PBKDF2="@ByteArray(c2FsdA==:aGFzaA==)"\n')

    state = qbit.reconcile(open_state(qbit))

    assert stored_password_is(qbit, state)
    assert qbit.qbittorrent.password_changes == 0


def test_the_exporter_reads_qbittorrent_with_the_login(qbit: QBittorrent) -> None:
    state = qbit.reconcile(open_state(qbit))

    service = plan(state, "qbittorrent-exporter").services["qbittorrent-exporter"]
    assert service.command == "/go/bin/qbittorrent-exporter"
    assert service.environment == {
        "QBITTORRENT_BASE_URL": "http://localhost:8080",
        "QBITTORRENT_USERNAME": "charmarr",
        "QBITTORRENT_PASSWORD": login(state)["password"],
        "EXPORTER_PORT": "8090",
    }
    assert not plan(state, "qbittorrent-exporter").checks


def test_waits_for_qbittorrent_to_answer(qbit: QBittorrent) -> None:
    qbit.qbittorrent.up = False

    state = qbit.reconcile(open_state(qbit, manager()))

    assert state.unit_status == testing.WaitingStatus("Waiting for workload")
    assert qbit.qbittorrent.writes == []
    assert not plan(state, "qbittorrent-exporter").services


# --- preferences and categories


def test_preferences_follow_the_trash_guides(qbit: QBittorrent) -> None:
    qbit.reconcile(open_state(qbit))

    assert qbit.qbittorrent.preferences == {
        "save_path": "/data/torrents",
        "auto_tmm_enabled": True,
        "torrent_changed_tmm_enabled": True,
        "category_changed_tmm_enabled": True,
        "save_path_changed_tmm_enabled": True,
    }


def test_each_media_manager_gets_a_category_in_its_folder(qbit: QBittorrent) -> None:
    relations = [manager("radarr"), manager("sonarr", "tv-4k"), manager("other", "mystery")]

    qbit.reconcile(open_state(qbit, *relations))

    assert qbit.qbittorrent.categories == {
        "radarr": "/data/torrents/movies",
        "tv-4k": "/data/torrents/tv",
        "mystery": "/data/torrents/other",
    }


def test_a_category_that_exists_is_left_alone(qbit: QBittorrent) -> None:
    qbit.qbittorrent.categories["radarr"] = "/data/mine"

    qbit.reconcile(open_state(qbit, manager("radarr")))

    assert qbit.qbittorrent.categories == {"radarr": "/data/mine"}


def test_removing_a_media_manager_keeps_its_category(qbit: QBittorrent) -> None:
    state = qbit.reconcile(open_state(qbit, manager("radarr")))

    qbit.reconcile(replace(state, relations=without(state, "download-client")))

    assert "radarr" in qbit.qbittorrent.categories


# --- what qBittorrent tells related apps


def test_tells_media_managers_how_to_log_in(qbit: QBittorrent) -> None:
    relation = manager("radarr")

    state = qbit.reconcile(open_state(qbit, relation))

    secret = next(s for s in state.secrets if s.label == "credentials")
    assert published(state, relation) == {
        "api_url": INTERNAL_URL,
        "credentials_secret_id": secret.id,
        "client": "qbittorrent",
        "client_type": "torrent",
        "instance_name": "qbittorrent",
        "api_key_secret_id": None,
        "base_path": None,
    }
    assert relation.id in secret.remote_grants


def test_tells_crowsnest_where_its_topology_is(qbit: QBittorrent) -> None:
    crowsnest = testing.Relation("crowsnest", remote_app_name="crowsnest")

    state = qbit.reconcile(open_state(qbit, crowsnest))

    assert published(state, crowsnest) == {
        "topology_url": f"http://qbittorrent.{MODEL}.svc.cluster.local:9099/metrics",
        "app_name": "qbittorrent",
        "model_name": MODEL,
    }


def test_relation_metrics_show_what_is_bound(qbit: QBittorrent) -> None:
    qbit.reconcile(open_state(qbit, manager("radarr"), vpn()))

    metrics = qbit.served_metrics()
    bound = 'charmarr_relation_bound{relation="%s",role="%s",required="%s"} %d'
    assert bound % ("media-storage", "requires", "true", 1) in metrics
    assert bound % ("vpn-gateway", "requires", "false", 1) in metrics
    assert bound % ("download-client", "provides", "false", 1) in metrics
    assert (
        'charmarr_relation_edge{relation="download-client",from_app="radarr",to_app="qbittorrent"} 1'
        in metrics
    )


@pytest.mark.parametrize(("unsafe", "value"), [(True, 1), (False, 0)])
def test_metrics_show_whether_unsafe_mode_is_on(
    qbit: QBittorrent, unsafe: bool, value: int
) -> None:
    qbit.reconcile(qbit.state(config={"unsafe-mode": unsafe}, leader=False))

    assert f"charmarr_unsafe_mode_enabled {value}" in qbit.served_metrics()


# --- storage


def test_without_storage_it_blocks(qbit: QBittorrent) -> None:
    state = qbit.reconcile(qbit.state(config={"unsafe-mode": True}))

    assert state.unit_status == testing.BlockedStatus("Waiting for media-storage relation")
    assert not plan(state).services


def test_the_media_volume_is_mounted_in_qbittorrent(qbit: QBittorrent) -> None:
    qbit.reconcile(open_state(qbit))

    pod = qbit.kube.pod_spec()
    claim = next(v for v in pod["volumes"] if v["name"] == "charmarr-shared-data")
    assert claim["persistentVolumeClaim"] == {"claimName": "charmarr-shared"}
    mounts = qbit.kube.container("qbittorrent")["volumeMounts"]
    assert {"name": "charmarr-shared-data", "mountPath": "/data"} in mounts


# --- credentials


def test_credentials_rotate_in_place_while_qbittorrent_runs(qbit: QBittorrent) -> None:
    state = qbit.reconcile(open_state(qbit))
    old = login(state)["password"]

    state = qbit.run(qbit.ctx.on.action("rotate-credentials"), state)
    state = qbit.reconcile(state)

    new = login(state)["password"]
    assert new != old
    assert stored_password_is(qbit, state)
    # qBittorrent writes its own password back when it stops, so a running one is told.
    assert qbit.qbittorrent.password_changes == 1
    assert qbit.ctx.action_results == {"result": "Done"}
    # Anyone in the pod can read a command line.
    assert not [c for c in qbit.qbittorrent.curls if any(new in arg for arg in c)]

    qbit.reconcile(state)
    assert qbit.qbittorrent.password_changes == 1


def test_rotated_credentials_reach_the_exporter(qbit: QBittorrent) -> None:
    state = qbit.reconcile(open_state(qbit))

    state = qbit.reconcile(qbit.run(qbit.ctx.on.action("rotate-credentials"), state))

    service = plan(state, "qbittorrent-exporter").services["qbittorrent-exporter"]
    assert service.environment["QBITTORRENT_PASSWORD"] == login(state)["password"]


def test_credentials_rotate_in_the_file_while_qbittorrent_is_stopped(qbit: QBittorrent) -> None:
    state = qbit.reconcile(open_state(qbit))
    stopped = replace(state, containers=qbit.containers())

    state = qbit.run(qbit.ctx.on.action("rotate-credentials"), stopped)

    assert stored_password_is(qbit, state)
    assert qbit.qbittorrent.password_changes == 0


def test_rotation_policy_follows_the_config(qbit: QBittorrent) -> None:
    state = qbit.reconcile(open_state(qbit, config={"credential-rotation": "monthly"}))

    secret = next(s for s in state.secrets if s.label == "credentials")
    assert secret.rotate == ops.SecretRotate.MONTHLY


# --- VPN


def test_without_a_gateway_nothing_runs_and_it_says_why(qbit: QBittorrent) -> None:
    # What a service that was never started looks like from outside.
    qbit.qbittorrent.up = False

    state = qbit.reconcile(qbit.state(storage()))

    assert state.unit_status == testing.BlockedStatus(BLOCKED)
    assert not plan(state).services
    assert not running(state)
    assert not qbit.conf.exists()
    assert qbit.qbittorrent.writes == []
    assert ("ConfigMap", "qbittorrent-gateway-client-config") not in qbit.kube.cluster.objects


def test_behind_a_gateway_it_runs_with_the_kill_switch(qbit: QBittorrent) -> None:
    gateway = vpn()

    state = qbit.reconcile(qbit.state(storage(), gateway))

    assert state.unit_status == testing.ActiveStatus()
    assert running(state)
    assert published(state, gateway) == {"instance_name": "qbittorrent"}
    settings = qbit.kube.cluster.objects["ConfigMap", "qbittorrent-gateway-client-config"]
    assert "killswitch.sh" in settings["data"]
    pod = qbit.kube.pod_spec()
    init = next(c for c in pod["initContainers"] if c["name"] == "vpn-route-init")
    assert "/config/killswitch.sh" in " ".join(init["command"])
    assert qbit.kube.container("vpn-route-sidecar")


def test_a_removed_gateway_blocks_and_leaves_the_kill_switch_and_the_service(
    qbit: QBittorrent,
) -> None:
    gateway = vpn()
    state = qbit.reconcile(qbit.state(storage(), gateway))
    pod = qbit.kube.pod_spec()
    service = plan(state).services["qbittorrent"]

    state = qbit.reconcile(
        replace(
            state,
            relations=without(state, "vpn-gateway"),
            config={"timezone": "Europe/London"},
        )
    )

    assert state.unit_status == testing.BlockedStatus(BLOCKED)
    settings = qbit.kube.cluster.objects["ConfigMap", "qbittorrent-gateway-client-config"]
    assert "killswitch.sh" in settings["data"]
    assert qbit.kube.pod_spec()["initContainers"] == pod["initContainers"]
    assert qbit.kube.container("vpn-route-sidecar")
    # Blocked, the charm no longer manages the service: it neither restarts nor changes it.
    assert plan(state).services["qbittorrent"] == service


def test_unsafe_mode_runs_without_a_gateway_and_without_routes(qbit: QBittorrent) -> None:
    state = qbit.reconcile(open_state(qbit))

    assert state.unit_status == testing.ActiveStatus()
    assert running(state)
    assert qbit.kube.container("vpn-route-sidecar") is None
    assert not qbit.kube.pod_spec().get("initContainers")
    assert ("ConfigMap", "qbittorrent-gateway-client-config") not in qbit.kube.cluster.objects


def test_unsafe_mode_takes_the_routes_away_with_the_gateway(qbit: QBittorrent) -> None:
    gateway = vpn()
    state = qbit.reconcile(qbit.state(storage(), gateway, config={"unsafe-mode": True}))

    qbit.reconcile(replace(state, relations=without(state, "vpn-gateway")))

    assert qbit.kube.container("vpn-route-sidecar") is None
    assert not qbit.kube.pod_spec().get("initContainers")


def test_waits_while_the_vpn_is_down(qbit: QBittorrent) -> None:
    state = qbit.reconcile(qbit.state(storage(), vpn(connected=False)))

    assert state.unit_status == testing.WaitingStatus("Waiting for VPN connection")


# --- other units and missing pieces


def test_other_units_only_register_the_readiness_check(qbit: QBittorrent) -> None:
    state = qbit.reconcile(qbit.state(storage(), leader=False))

    assert "qbittorrent-ready" in plan(state).checks
    assert not plan(state).services
    assert not state.secrets
    assert state.unit_status == testing.WaitingStatus("Standby (non-leader)")


def test_without_pebble_it_waits(qbit: QBittorrent) -> None:
    state = qbit.reconcile(open_state(qbit, containers=qbit.containers(can_connect=False)))

    assert state.unit_status == testing.WaitingStatus("Waiting for container qbittorrent")
