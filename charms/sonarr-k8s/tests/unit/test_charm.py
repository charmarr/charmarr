# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""What Sonarr, the cluster and Juju look like after a hook."""

from dataclasses import replace

import ops
import pytest
from conftest import (
    MODEL,
    Sonarr,
    api_key,
    ingress,
    prowlarr,
    published,
    qbittorrent,
    sabnzbd,
    seerr,
    storage,
    vpn,
)
from ops import testing

# Today's charm does this differently, on purpose. Remove the mark once the new charm passes.
CHANGE = pytest.mark.xfail(strict=True, reason="intended behaviour change, phase 4")

INTERNAL_URL = f"http://sonarr.{MODEL}.svc.cluster.local:8989"


def layer(state: testing.State, container: str = "sonarr") -> ops.pebble.Plan:
    return state.get_container(container).plan


# --- the app


def test_first_hook_configures_and_starts_sonarr(sonarr: Sonarr) -> None:
    state = sonarr.reconcile(sonarr.state(storage(puid=1001, pgid=1002)))

    key = api_key(state)
    assert sonarr.setting("ApiKey") == key
    assert sonarr.setting("Port") == "8989"
    assert sonarr.setting("BindAddress") == "*"
    assert sonarr.setting("UrlBase") == "/sonarr"
    service = layer(state).services["sonarr"]
    assert service.command == "/app/sonarr/bin/Sonarr -nobrowser -data=/config"
    assert (service.user_id, service.group_id) == (1001, 1002)
    assert {k: service.environment[k] for k in ("HOME", "TZ", "TMPDIR")} == {
        "HOME": "/config",
        "TZ": "Etc/UTC",
        "TMPDIR": "/tmp",
    }
    assert layer(state).checks["sonarr-ready"].http == {"url": "http://localhost:8989/sonarr/ping"}
    assert (
        state.get_container("sonarr").service_statuses["sonarr"] == ops.pebble.ServiceStatus.ACTIVE
    )
    assert 8989 in {port.port for port in state.opened_ports}
    assert state.unit_status == testing.ActiveStatus()


def test_users_exist_for_the_storage_ids(sonarr: Sonarr) -> None:
    sonarr.reconcile(sonarr.state(storage(puid=1001, pgid=1002)))

    assert ":1001:1002:" in (sonarr.folders["etc"] / "passwd").read_text()
    assert ":1002:" in (sonarr.folders["etc"] / "group").read_text()


def test_config_belongs_to_the_storage_user(sonarr: Sonarr) -> None:
    sonarr.reconcile(sonarr.state(storage(puid=2001, pgid=2002)))

    assert ["chown", "-R", "2001:2002", "/config"] in sonarr.commands("sonarr")


def test_user_settings_in_config_xml_survive(sonarr: Sonarr) -> None:
    (sonarr.folders["config"] / "config.xml").write_text(
        "<Config>\n  <AuthenticationMethod>Forms</AuthenticationMethod>\n"
        "  <ApiKey>old</ApiKey>\n  <LogLevel>debug</LogLevel>\n</Config>\n"
    )

    state = sonarr.reconcile(sonarr.state(storage()))

    assert sonarr.setting("AuthenticationMethod") == "Forms"
    assert sonarr.setting("LogLevel") == "debug"
    assert sonarr.setting("ApiKey") == api_key(state)


def test_exporter_reads_sonarr_with_the_key(sonarr: Sonarr) -> None:
    state = sonarr.reconcile(sonarr.state(storage()))

    service = layer(state, "scraparr").services["scraparr"]
    assert service.environment["SONARR_URL"] == "http://localhost:8989"
    assert service.environment["SONARR_API_KEY"] == api_key(state)


def test_second_hook_restarts_nothing_and_changes_nothing_in_sonarr(sonarr: Sonarr) -> None:
    relation, secret = qbittorrent()
    state = sonarr.reconcile(sonarr.state(storage(), relation, seerr(), secrets={secret}))
    sonarr.kube.restart_pod()
    state = sonarr.reconcile(state)
    config, generation = sonarr.config_xml(), sonarr.kube.statefulset()["metadata"]["generation"]
    writes = list(sonarr.sonarr.writes)

    again = sonarr.reconcile(state)

    assert sonarr.config_xml() == config
    assert sonarr.kube.statefulset()["metadata"]["generation"] == generation
    assert sonarr.sonarr.writes == writes
    assert again.get_relation(relation.id) == state.get_relation(relation.id)


# --- ingress and URL base


def test_url_base_follows_the_ingress(sonarr: Sonarr) -> None:
    relation = prowlarr()
    state = sonarr.reconcile(sonarr.state(storage(), ingress(), relation))

    assert sonarr.setting("UrlBase") == "/media-sonarr"
    assert layer(state).checks["sonarr-ready"].http == {
        "url": "http://localhost:8989/media-sonarr/ping"
    }
    assert published(state, relation)["base_path"] == "/media-sonarr"


def test_ingress_at_the_root_means_no_url_base(sonarr: Sonarr) -> None:
    sonarr.reconcile(sonarr.state(storage(), ingress("http://sonarr.example.com/")))

    assert sonarr.setting("UrlBase") is None


def test_url_base_change_restarts_sonarr(sonarr: Sonarr) -> None:
    state = sonarr.reconcile(sonarr.state(storage()))
    before = layer(state).services["sonarr"].environment

    state = sonarr.reconcile(replace(state, relations={*state.relations, ingress()}))

    assert layer(state).services["sonarr"].environment != before
    assert state.unit_status == testing.ActiveStatus()


# --- shared storage


def test_shared_storage_is_mounted(sonarr: Sonarr) -> None:
    sonarr.reconcile(sonarr.state(storage("media-pvc", pgid=1002)))

    pod = sonarr.kube.pod_spec()
    volume = next(v for v in pod["volumes"] if v["name"] == "charmarr-shared-data")
    assert volume["persistentVolumeClaim"] == {"claimName": "media-pvc"}
    container = sonarr.kube.container("sonarr")
    assert container
    assert {"name": "charmarr-shared-data", "mountPath": "/data"} in container["volumeMounts"]
    assert pod["securityContext"]["fsGroup"] == 1002


# --- download clients


def clients(sonarr: Sonarr) -> dict[str, dict[str, object]]:
    found = {}
    for client in sonarr.sonarr.download_clients.values():
        fields = {field["name"]: field["value"] for field in client["fields"]}
        found[client["name"]] = {"implementation": client["implementation"], **fields}
    return found


def test_download_clients_are_added(sonarr: Sonarr) -> None:
    torrent, credentials = qbittorrent()
    usenet, key = sabnzbd()

    sonarr.reconcile(sonarr.state(storage(), torrent, usenet, secrets={credentials, key}))

    assert clients(sonarr) == {
        "qbittorrent": {
            "implementation": "QBittorrent",
            "host": f"qbittorrent.{MODEL}.svc.cluster.local",
            "port": 8080,
            "useSsl": False,
            "urlBase": "",
            "username": "admin",
            "password": "hunter2",
            "tvCategory": "sonarr",
        },
        "sabnzbd": {
            "implementation": "Sabnzbd",
            "host": f"sabnzbd.{MODEL}.svc.cluster.local",
            "port": 8080,
            "useSsl": False,
            "urlBase": "",
            "apiKey": "sabkey",
            "tvCategory": "sonarr",
        },
    }


def test_a_changed_client_is_updated_and_a_departed_one_removed(sonarr: Sonarr) -> None:
    torrent, credentials = qbittorrent()
    usenet, key = sabnzbd()
    state = sonarr.reconcile(sonarr.state(storage(), torrent, usenet, secrets={credentials, key}))

    moved, new_credentials = qbittorrent(port=9090)
    moved = replace(moved, id=torrent.id)
    changed = replace(
        state, relations={storage(), moved}, secrets={*state.secrets, new_credentials}
    )
    sonarr.reconcile(changed)

    assert set(clients(sonarr)) == {"qbittorrent"}
    assert clients(sonarr)["qbittorrent"]["port"] == 9090


@CHANGE
def test_removing_the_last_client_removes_it_from_sonarr(sonarr: Sonarr) -> None:
    torrent, credentials = qbittorrent()
    state = sonarr.reconcile(sonarr.state(storage(), torrent, secrets={credentials}))

    sonarr.reconcile(replace(state, relations={storage()}))

    assert clients(sonarr) == {}


@CHANGE
def test_a_client_with_unreadable_data_is_kept(sonarr: Sonarr) -> None:
    torrent, credentials = qbittorrent()
    usenet, key = sabnzbd()
    state = sonarr.reconcile(sonarr.state(storage(), torrent, usenet, secrets={credentials, key}))

    broken = replace(usenet, remote_app_data={"config": "{not json"})
    sonarr.reconcile(replace(state, relations={storage(), torrent, broken}))

    assert set(clients(sonarr)) == {"qbittorrent", "sabnzbd"}


# --- root folder and profiles


@pytest.mark.parametrize(
    ("variant", "folder"),
    [("standard", "/data/media/tv"), ("4k", "/data/media/tv-uhd")],
)
def test_root_folder_for_the_variant(sonarr: Sonarr, variant: str, folder: str) -> None:
    write_template(sonarr, "web-2160p")
    sonarr.reconcile(sonarr.state(storage(), config={"variant": variant}))

    assert [f["path"] for f in sonarr.sonarr.root_folders] == [folder]


def test_root_folder_is_only_added(sonarr: Sonarr) -> None:
    sonarr.sonarr.root_folders.append({"id": 99, "path": "/data/old", "accessible": True})

    state = sonarr.reconcile(sonarr.state(storage()))
    sonarr.reconcile(state)

    assert [f["path"] for f in sonarr.sonarr.root_folders] == ["/data/old", "/data/media/tv"]


def write_template(sonarr: Sonarr, name: str) -> None:
    from conftest import RECYCLARR_TEMPLATE

    folder = sonarr.folders["recyclarr"] / "configs"
    folder.mkdir(exist_ok=True)
    (folder / f"{name}.yml").write_text(RECYCLARR_TEMPLATE)


def test_trash_profiles_are_synced_for_the_variant(sonarr: Sonarr) -> None:
    write_template(sonarr, "web-2160p")

    state = sonarr.reconcile(sonarr.state(storage(), config={"variant": "4k"}))

    commands = sonarr.commands("recyclarr")
    assert [
        "/app/recyclarr/recyclarr",
        "config",
        "create",
        "--template",
        "web-2160p",
    ] in commands
    assert ["/app/recyclarr/recyclarr", "sync"] in commands
    config = (sonarr.folders["recyclarr"] / "configs" / "web-2160p.yml").read_text()
    assert "base_url: http://localhost:8989/sonarr" in config
    assert f"api_key: {api_key(state)}" in config


def test_standard_variant_syncs_no_profiles(sonarr: Sonarr) -> None:
    sonarr.reconcile(sonarr.state(storage()))

    assert sonarr.commands("recyclarr") == []


@CHANGE
def test_trash_profiles_sync_once_a_day_not_every_hook(sonarr: Sonarr) -> None:
    write_template(sonarr, "web-2160p")
    state = sonarr.reconcile(sonarr.state(storage(), config={"variant": "4k"}))
    synced = len(sonarr.commands("recyclarr"))

    sonarr.reconcile(state)

    assert len(sonarr.commands("recyclarr")) == synced


# --- what Sonarr tells related apps


def test_tells_prowlarr_and_download_clients_about_itself(sonarr: Sonarr) -> None:
    indexer = prowlarr()
    torrent, credentials = qbittorrent()

    state = sonarr.reconcile(sonarr.state(storage(), indexer, torrent, secrets={credentials}))

    secret = next(s for s in state.secrets if s.label == "api-key")
    assert published(state, indexer) == {
        "api_url": INTERNAL_URL,
        "api_key_secret_id": secret.id,
        "manager": "sonarr",
        "instance_name": "sonarr",
        "base_path": "/sonarr",
    }
    assert indexer.id in secret.remote_grants
    assert published(state, torrent) == {"manager": "sonarr", "instance_name": "sonarr"}


def test_tells_request_managers_about_profiles_and_folders(sonarr: Sonarr) -> None:
    write_template(sonarr, "web-2160p")
    requester = seerr()

    state = sonarr.reconcile(sonarr.state(storage(), requester, config={"variant": "4k"}))

    secret = next(s for s in state.secrets if s.label == "api-key")
    assert published(state, requester) == {
        "api_url": INTERNAL_URL,
        "api_key_secret_id": secret.id,
        "manager": "sonarr",
        "instance_name": "sonarr",
        "base_path": "/sonarr",
        "quality_profiles": [{"id": 1, "name": "Any"}, {"id": 4, "name": "HD-1080p"}],
        "root_folders": ["/data/media/tv-uhd"],
        "variant": "4k",
    }
    assert requester.id in secret.remote_grants


def test_tells_crowsnest_where_its_topology_is(sonarr: Sonarr) -> None:
    crowsnest = testing.Relation("crowsnest", remote_app_name="crowsnest")

    state = sonarr.reconcile(sonarr.state(storage(), crowsnest))

    assert published(state, crowsnest) == {
        "topology_url": f"http://sonarr.{MODEL}.svc.cluster.local:9099/metrics",
        "app_name": "sonarr",
        "model_name": MODEL,
    }


def test_relation_metrics_show_what_is_bound(sonarr: Sonarr) -> None:
    sonarr.reconcile(sonarr.state(storage(), prowlarr()))

    metrics = sonarr.served_metrics()
    bound = 'charmarr_relation_bound{relation="%s",role="requires",required="true"} %d'
    assert bound % ("media-storage", 1) in metrics
    assert bound % ("media-indexer", 1) in metrics
    assert bound % ("download-client", 0) in metrics
    assert (
        'charmarr_relation_edge{relation="media-indexer",from_app="sonarr",to_app="prowlarr"} 1'
        in metrics
    )


# --- VPN


def test_vpn_routes_the_pod_through_the_gateway(sonarr: Sonarr) -> None:
    gateway = vpn()

    state = sonarr.reconcile(sonarr.state(storage(), gateway))

    assert published(state, gateway) == {"instance_name": "sonarr"}
    settings = sonarr.kube.cluster.objects["ConfigMap", "sonarr-gateway-client-config"]
    assert settings["data"]["settings.sh"] == "\n".join(
        [
            'K8S_DNS_IPS="10.152.183.10"',
            'NOT_ROUTED_TO_GATEWAY_CIDRS="10.1.0.0/16 10.152.183.0/24"',
            'VXLAN_ID="42"',
            'VXLAN_IP_NETWORK="172.16.0"',
            'VXLAN_PORT="4790"',
        ]
    )
    pod = sonarr.kube.pod_spec()
    assert [c["name"] for c in pod["initContainers"]] == ["vpn-route-init"]
    assert sonarr.kube.container("vpn-route-sidecar")
    assert any(v["name"] == "pod-gateway-config" for v in pod["volumes"])


def test_vpn_removed_takes_the_routes_away(sonarr: Sonarr) -> None:
    state = sonarr.reconcile(sonarr.state(storage(), vpn()))

    sonarr.reconcile(replace(state, relations={storage()}))

    pod = sonarr.kube.pod_spec()
    assert not pod.get("initContainers")
    assert sonarr.kube.container("vpn-route-sidecar") is None
    assert ("ConfigMap", "sonarr-gateway-client-config") not in sonarr.kube.cluster.objects


def test_waits_while_the_vpn_is_down(sonarr: Sonarr) -> None:
    state = sonarr.reconcile(sonarr.state(storage(), vpn(connected=False)))

    assert state.unit_status == testing.WaitingStatus("Waiting for VPN connection")


# --- other units and missing pieces


def test_other_units_only_register_the_readiness_check(sonarr: Sonarr) -> None:
    state = sonarr.reconcile(sonarr.state(storage(), leader=False))

    assert "sonarr-ready" in layer(state).checks
    assert not layer(state).services
    assert not state.secrets
    assert state.unit_status == testing.WaitingStatus("Standby (non-leader)")


def test_scaling_blocks_the_other_units(sonarr: Sonarr) -> None:
    state = sonarr.reconcile(sonarr.state(storage(), leader=False, planned_units=2))

    assert state.unit_status == testing.BlockedStatus(
        "Scaling not supported - only leader runs workload"
    )


def test_without_storage_it_is_blocked(sonarr: Sonarr) -> None:
    state = sonarr.reconcile(sonarr.state())

    assert state.unit_status == testing.BlockedStatus("Waiting for media-storage relation")
    assert not layer(state).services


def test_without_pebble_it_waits(sonarr: Sonarr) -> None:
    state = sonarr.reconcile(
        sonarr.state(storage(), containers=sonarr.containers(can_connect=False))
    )

    assert state.unit_status == testing.WaitingStatus("Waiting for Pebble")


def test_waits_for_sonarr_to_answer(sonarr: Sonarr) -> None:
    sonarr.sonarr.up = False

    state = sonarr.reconcile(sonarr.state(storage()))

    assert state.unit_status == testing.WaitingStatus("Waiting for workload")
    assert sonarr.sonarr.root_folders == []


# --- API key


def test_rotation_replaces_the_key_everywhere(sonarr: Sonarr) -> None:
    state = sonarr.reconcile(sonarr.state(storage()))
    old = api_key(state)
    secret = next(s for s in state.secrets if s.label == "api-key")

    state = sonarr.run(sonarr.ctx.on.secret_rotate(secret), state)

    new = api_key(state)
    assert new != old
    assert sonarr.setting("ApiKey") == new
    assert layer(state, "scraparr").services["scraparr"].environment["SONARR_API_KEY"] == new
    assert state.unit_status == testing.ActiveStatus()


def test_rotation_policy_follows_the_config(sonarr: Sonarr) -> None:
    state = sonarr.reconcile(sonarr.state(storage(), config={"api-key-rotation": "monthly"}))

    secret = next(s for s in state.secrets if s.label == "api-key")
    assert secret.rotate == ops.SecretRotate.MONTHLY
