# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""What Radarr, the cluster and Juju look like after a hook."""

from dataclasses import replace

import ops
import pytest
from conftest import (
    MODEL,
    Radarr,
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

INTERNAL_URL = f"http://radarr.{MODEL}.svc.cluster.local:7878"


def layer(state: testing.State, container: str = "radarr") -> ops.pebble.Plan:
    return state.get_container(container).plan


# --- the app


def test_first_hook_configures_and_starts_radarr(radarr: Radarr) -> None:
    state = radarr.reconcile(radarr.state(storage(puid=1001, pgid=1002)))

    key = api_key(state)
    assert radarr.setting("ApiKey") == key
    assert radarr.setting("Port") == "7878"
    assert radarr.setting("BindAddress") == "*"
    assert radarr.setting("UrlBase") == "/radarr"
    service = layer(state).services["radarr"]
    assert service.command == "/app/radarr/bin/Radarr -nobrowser -data=/config"
    assert (service.user_id, service.group_id) == (1001, 1002)
    assert {k: service.environment[k] for k in ("HOME", "TZ", "TMPDIR")} == {
        "HOME": "/config",
        "TZ": "Etc/UTC",
        "TMPDIR": "/tmp",
    }
    assert layer(state).checks["radarr-ready"].http == {"url": "http://localhost:7878/radarr/ping"}
    assert (
        state.get_container("radarr").service_statuses["radarr"] == ops.pebble.ServiceStatus.ACTIVE
    )
    assert 7878 in {port.port for port in state.opened_ports}
    assert state.unit_status == testing.ActiveStatus()


def test_users_exist_for_the_storage_ids(radarr: Radarr) -> None:
    radarr.reconcile(radarr.state(storage(puid=1001, pgid=1002)))

    assert ":1001:1002:" in (radarr.folders["etc"] / "passwd").read_text()
    assert ":1002:" in (radarr.folders["etc"] / "group").read_text()


def test_config_belongs_to_the_storage_user(radarr: Radarr) -> None:
    radarr.reconcile(radarr.state(storage(puid=2001, pgid=2002)))

    assert ["chown", "-R", "2001:2002", "/config"] in radarr.commands("radarr")


def test_user_settings_in_config_xml_survive(radarr: Radarr) -> None:
    (radarr.folders["config"] / "config.xml").write_text(
        "<Config>\n  <AuthenticationMethod>Forms</AuthenticationMethod>\n"
        "  <ApiKey>old</ApiKey>\n  <LogLevel>debug</LogLevel>\n</Config>\n"
    )

    state = radarr.reconcile(radarr.state(storage()))

    assert radarr.setting("AuthenticationMethod") == "Forms"
    assert radarr.setting("LogLevel") == "debug"
    assert radarr.setting("ApiKey") == api_key(state)


def test_exporter_reads_radarr_with_the_key(radarr: Radarr) -> None:
    state = radarr.reconcile(radarr.state(storage()))

    service = layer(state, "scraparr").services["scraparr"]
    assert service.environment["RADARR_URL"] == "http://localhost:7878"
    assert service.environment["RADARR_API_KEY"] == api_key(state)


def test_second_hook_restarts_nothing_and_changes_nothing_in_radarr(radarr: Radarr) -> None:
    relation, secret = qbittorrent()
    state = radarr.reconcile(radarr.state(storage(), relation, seerr(), secrets={secret}))
    radarr.kube.restart_pod()
    state = radarr.reconcile(state)
    config, generation = radarr.config_xml(), radarr.kube.statefulset()["metadata"]["generation"]
    writes = list(radarr.radarr.writes)

    again = radarr.reconcile(state)

    assert radarr.config_xml() == config
    assert radarr.kube.statefulset()["metadata"]["generation"] == generation
    assert radarr.radarr.writes == writes
    assert again.get_relation(relation.id) == state.get_relation(relation.id)


# --- ingress and URL base


def test_url_base_follows_the_ingress(radarr: Radarr) -> None:
    relation = prowlarr()
    state = radarr.reconcile(radarr.state(storage(), ingress(), relation))

    assert radarr.setting("UrlBase") == "/media-radarr"
    assert layer(state).checks["radarr-ready"].http == {
        "url": "http://localhost:7878/media-radarr/ping"
    }
    assert published(state, relation)["base_path"] == "/media-radarr"


def test_ingress_at_the_root_means_no_url_base(radarr: Radarr) -> None:
    radarr.reconcile(radarr.state(storage(), ingress("http://radarr.example.com/")))

    assert radarr.setting("UrlBase") is None


def test_url_base_change_restarts_radarr(radarr: Radarr) -> None:
    state = radarr.reconcile(radarr.state(storage()))
    before = layer(state).services["radarr"].environment

    state = radarr.reconcile(replace(state, relations={*state.relations, ingress()}))

    assert layer(state).services["radarr"].environment != before
    assert state.unit_status == testing.ActiveStatus()


# --- shared storage


def test_shared_storage_is_mounted(radarr: Radarr) -> None:
    radarr.reconcile(radarr.state(storage("media-pvc", pgid=1002)))

    pod = radarr.kube.pod_spec()
    volume = next(v for v in pod["volumes"] if v["name"] == "charmarr-shared-data")
    assert volume["persistentVolumeClaim"] == {"claimName": "media-pvc"}
    container = radarr.kube.container("radarr")
    assert container
    assert {"name": "charmarr-shared-data", "mountPath": "/data"} in container["volumeMounts"]
    assert pod["securityContext"]["fsGroup"] == 1002


# --- download clients


def clients(radarr: Radarr) -> dict[str, dict[str, object]]:
    found = {}
    for client in radarr.radarr.download_clients.values():
        fields = {field["name"]: field["value"] for field in client["fields"]}
        found[client["name"]] = {"implementation": client["implementation"], **fields}
    return found


def test_download_clients_are_added(radarr: Radarr) -> None:
    torrent, credentials = qbittorrent()
    usenet, key = sabnzbd()

    radarr.reconcile(radarr.state(storage(), torrent, usenet, secrets={credentials, key}))

    assert clients(radarr) == {
        "qbittorrent": {
            "implementation": "QBittorrent",
            "host": f"qbittorrent.{MODEL}.svc.cluster.local",
            "port": 8080,
            "useSsl": False,
            "urlBase": "",
            "username": "admin",
            "password": "hunter2",
            "movieCategory": "radarr",
        },
        "sabnzbd": {
            "implementation": "Sabnzbd",
            "host": f"sabnzbd.{MODEL}.svc.cluster.local",
            "port": 8080,
            "useSsl": False,
            "urlBase": "",
            "apiKey": "sabkey",
            "movieCategory": "radarr",
        },
    }


def test_a_changed_client_is_updated_and_a_departed_one_removed(radarr: Radarr) -> None:
    torrent, credentials = qbittorrent()
    usenet, key = sabnzbd()
    state = radarr.reconcile(radarr.state(storage(), torrent, usenet, secrets={credentials, key}))

    moved, new_credentials = qbittorrent(port=9090)
    moved = replace(moved, id=torrent.id)
    changed = replace(
        state, relations={storage(), moved}, secrets={*state.secrets, new_credentials}
    )
    radarr.reconcile(changed)

    assert set(clients(radarr)) == {"qbittorrent"}
    assert clients(radarr)["qbittorrent"]["port"] == 9090


@CHANGE
def test_removing_the_last_client_removes_it_from_radarr(radarr: Radarr) -> None:
    torrent, credentials = qbittorrent()
    state = radarr.reconcile(radarr.state(storage(), torrent, secrets={credentials}))

    radarr.reconcile(replace(state, relations={storage()}))

    assert clients(radarr) == {}


@CHANGE
def test_a_client_with_unreadable_data_is_kept(radarr: Radarr) -> None:
    torrent, credentials = qbittorrent()
    usenet, key = sabnzbd()
    state = radarr.reconcile(radarr.state(storage(), torrent, usenet, secrets={credentials, key}))

    broken = replace(usenet, remote_app_data={"config": "{not json"})
    radarr.reconcile(replace(state, relations={storage(), torrent, broken}))

    assert set(clients(radarr)) == {"qbittorrent", "sabnzbd"}


# --- root folder and profiles


@pytest.mark.parametrize(
    ("variant", "folder"),
    [("standard", "/data/media/movies"), ("4k", "/data/media/movies-uhd")],
)
def test_root_folder_for_the_variant(radarr: Radarr, variant: str, folder: str) -> None:
    write_template(radarr, "uhd-bluray-web")
    radarr.reconcile(radarr.state(storage(), config={"variant": variant}))

    assert [f["path"] for f in radarr.radarr.root_folders] == [folder]


def test_root_folder_is_only_added(radarr: Radarr) -> None:
    radarr.radarr.root_folders.append({"id": 99, "path": "/data/old", "accessible": True})

    state = radarr.reconcile(radarr.state(storage()))
    radarr.reconcile(state)

    assert [f["path"] for f in radarr.radarr.root_folders] == ["/data/old", "/data/media/movies"]


def write_template(radarr: Radarr, name: str) -> None:
    from conftest import RECYCLARR_TEMPLATE

    folder = radarr.folders["recyclarr"] / "configs"
    folder.mkdir(exist_ok=True)
    (folder / f"{name}.yml").write_text(RECYCLARR_TEMPLATE)


def test_trash_profiles_are_synced_for_the_variant(radarr: Radarr) -> None:
    write_template(radarr, "uhd-bluray-web")

    state = radarr.reconcile(radarr.state(storage(), config={"variant": "4k"}))

    commands = radarr.commands("recyclarr")
    assert [
        "/app/recyclarr/recyclarr",
        "config",
        "create",
        "--template",
        "uhd-bluray-web",
    ] in commands
    assert ["/app/recyclarr/recyclarr", "sync"] in commands
    config = (radarr.folders["recyclarr"] / "configs" / "uhd-bluray-web.yml").read_text()
    assert "base_url: http://localhost:7878/radarr" in config
    assert f"api_key: {api_key(state)}" in config


def test_standard_variant_syncs_no_profiles(radarr: Radarr) -> None:
    radarr.reconcile(radarr.state(storage()))

    assert radarr.commands("recyclarr") == []


@CHANGE
def test_trash_profiles_sync_once_a_day_not_every_hook(radarr: Radarr) -> None:
    write_template(radarr, "uhd-bluray-web")
    state = radarr.reconcile(radarr.state(storage(), config={"variant": "4k"}))
    synced = len(radarr.commands("recyclarr"))

    radarr.reconcile(state)

    assert len(radarr.commands("recyclarr")) == synced


# --- what Radarr tells related apps


def test_tells_prowlarr_and_download_clients_about_itself(radarr: Radarr) -> None:
    indexer = prowlarr()
    torrent, credentials = qbittorrent()

    state = radarr.reconcile(radarr.state(storage(), indexer, torrent, secrets={credentials}))

    secret = next(s for s in state.secrets if s.label == "api-key")
    assert published(state, indexer) == {
        "api_url": INTERNAL_URL,
        "api_key_secret_id": secret.id,
        "manager": "radarr",
        "instance_name": "radarr",
        "base_path": "/radarr",
    }
    assert indexer.id in secret.remote_grants
    assert published(state, torrent) == {"manager": "radarr", "instance_name": "radarr"}


def test_tells_request_managers_about_profiles_and_folders(radarr: Radarr) -> None:
    write_template(radarr, "uhd-bluray-web")
    requester = seerr()

    state = radarr.reconcile(radarr.state(storage(), requester, config={"variant": "4k"}))

    secret = next(s for s in state.secrets if s.label == "api-key")
    assert published(state, requester) == {
        "api_url": INTERNAL_URL,
        "api_key_secret_id": secret.id,
        "manager": "radarr",
        "instance_name": "radarr",
        "base_path": "/radarr",
        "quality_profiles": [{"id": 1, "name": "Any"}, {"id": 4, "name": "HD-1080p"}],
        "root_folders": ["/data/media/movies-uhd"],
        "variant": "4k",
    }
    assert requester.id in secret.remote_grants


def test_tells_crowsnest_where_its_topology_is(radarr: Radarr) -> None:
    crowsnest = testing.Relation("crowsnest", remote_app_name="crowsnest")

    state = radarr.reconcile(radarr.state(storage(), crowsnest))

    assert published(state, crowsnest) == {
        "topology_url": f"http://radarr.{MODEL}.svc.cluster.local:9099/metrics",
        "app_name": "radarr",
        "model_name": MODEL,
    }


def test_relation_metrics_show_what_is_bound(radarr: Radarr) -> None:
    radarr.reconcile(radarr.state(storage(), prowlarr()))

    metrics = radarr.served_metrics()
    bound = 'charmarr_relation_bound{relation="%s",role="requires",required="true"} %d'
    assert bound % ("media-storage", 1) in metrics
    assert bound % ("media-indexer", 1) in metrics
    assert bound % ("download-client", 0) in metrics
    assert (
        'charmarr_relation_edge{relation="media-indexer",from_app="radarr",to_app="prowlarr"} 1'
        in metrics
    )


# --- VPN


def test_vpn_routes_the_pod_through_the_gateway(radarr: Radarr) -> None:
    gateway = vpn()

    state = radarr.reconcile(radarr.state(storage(), gateway))

    assert published(state, gateway) == {"instance_name": "radarr"}
    settings = radarr.kube.cluster.objects["ConfigMap", "radarr-gateway-client-config"]
    assert settings["data"]["settings.sh"] == "\n".join(
        [
            'K8S_DNS_IPS="10.152.183.10"',
            'NOT_ROUTED_TO_GATEWAY_CIDRS="10.1.0.0/16 10.152.183.0/24"',
            'VXLAN_ID="42"',
            'VXLAN_IP_NETWORK="172.16.0"',
            'VXLAN_PORT="4790"',
        ]
    )
    pod = radarr.kube.pod_spec()
    assert [c["name"] for c in pod["initContainers"]] == ["vpn-route-init"]
    assert radarr.kube.container("vpn-route-sidecar")
    assert any(v["name"] == "pod-gateway-config" for v in pod["volumes"])


def test_vpn_removed_takes_the_routes_away(radarr: Radarr) -> None:
    state = radarr.reconcile(radarr.state(storage(), vpn()))

    radarr.reconcile(replace(state, relations={storage()}))

    pod = radarr.kube.pod_spec()
    assert not pod.get("initContainers")
    assert radarr.kube.container("vpn-route-sidecar") is None
    assert ("ConfigMap", "radarr-gateway-client-config") not in radarr.kube.cluster.objects


def test_waits_while_the_vpn_is_down(radarr: Radarr) -> None:
    state = radarr.reconcile(radarr.state(storage(), vpn(connected=False)))

    assert state.unit_status == testing.WaitingStatus("Waiting for VPN connection")


# --- other units and missing pieces


def test_other_units_only_register_the_readiness_check(radarr: Radarr) -> None:
    state = radarr.reconcile(radarr.state(storage(), leader=False))

    assert "radarr-ready" in layer(state).checks
    assert not layer(state).services
    assert not state.secrets
    assert state.unit_status == testing.WaitingStatus("Standby (non-leader)")


def test_scaling_blocks_the_other_units(radarr: Radarr) -> None:
    state = radarr.reconcile(radarr.state(storage(), leader=False, planned_units=2))

    assert state.unit_status == testing.BlockedStatus(
        "Scaling not supported - only leader runs workload"
    )


def test_without_storage_it_is_blocked(radarr: Radarr) -> None:
    state = radarr.reconcile(radarr.state())

    assert state.unit_status == testing.BlockedStatus("Waiting for media-storage relation")
    assert not layer(state).services


def test_without_pebble_it_waits(radarr: Radarr) -> None:
    state = radarr.reconcile(
        radarr.state(storage(), containers=radarr.containers(can_connect=False))
    )

    assert state.unit_status == testing.WaitingStatus("Waiting for Pebble")


def test_waits_for_radarr_to_answer(radarr: Radarr) -> None:
    radarr.radarr.up = False

    state = radarr.reconcile(radarr.state(storage()))

    assert state.unit_status == testing.WaitingStatus("Waiting for workload")
    assert radarr.radarr.root_folders == []


# --- API key


def test_rotation_replaces_the_key_everywhere(radarr: Radarr) -> None:
    state = radarr.reconcile(radarr.state(storage()))
    old = api_key(state)
    secret = next(s for s in state.secrets if s.label == "api-key")

    state = radarr.run(radarr.ctx.on.secret_rotate(secret), state)

    new = api_key(state)
    assert new != old
    assert radarr.setting("ApiKey") == new
    assert layer(state, "scraparr").services["scraparr"].environment["RADARR_API_KEY"] == new
    assert state.unit_status == testing.ActiveStatus()


def test_rotation_policy_follows_the_config(radarr: Radarr) -> None:
    state = radarr.reconcile(radarr.state(storage(), config={"api-key-rotation": "monthly"}))

    secret = next(s for s in state.secrets if s.label == "api-key")
    assert secret.rotate == ops.SecretRotate.MONTHLY
