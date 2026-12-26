# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""What Prowlarr, the cluster and Juju look like after a hook."""

import os
from dataclasses import replace
from pathlib import Path
from typing import Any

import ops
import pytest
from conftest import (
    MODEL,
    Prowlarr,
    api_key,
    flaresolverr,
    ingress,
    published,
    radarr,
    sonarr,
    vpn,
)
from ops import testing

INTERNAL_URL = f"http://prowlarr.{MODEL}.svc.cluster.local:9696"
RADARR_CATEGORIES = [2000, 2010, 2020, 2030, 2040, 2045, 2050, 2060, 2070, 2080, 2090]
SONARR_CATEGORIES = [5000, 5010, 5020, 5030, 5040, 5045, 5050, 5060, 5070, 5080, 5090]


def layer(state: testing.State, container: str = "prowlarr") -> ops.pebble.Plan:
    return state.get_container(container).plan


# --- the app


def test_first_hook_configures_and_starts_prowlarr(prowlarr: Prowlarr) -> None:
    state = prowlarr.reconcile(prowlarr.state())

    key = api_key(state)
    assert prowlarr.setting("ApiKey") == key
    assert prowlarr.setting("Port") == "9696"
    assert prowlarr.setting("BindAddress") == "*"
    assert prowlarr.setting("UrlBase") == "/prowlarr"
    service = layer(state).services["prowlarr"]
    assert service.command == "/app/prowlarr/bin/Prowlarr -nobrowser -data=/config"
    assert (service.user_id, service.group_id) == (os.getuid(), os.getuid())
    assert {k: service.environment[k] for k in ("HOME", "TZ", "TMPDIR")} == {
        "HOME": "/config",
        "TZ": "Etc/UTC",
        "TMPDIR": "/tmp",
    }
    assert layer(state).checks["prowlarr-ready"].http == {
        "url": "http://localhost:9696/prowlarr/ping"
    }
    assert (
        state.get_container("prowlarr").service_statuses["prowlarr"]
        == ops.pebble.ServiceStatus.ACTIVE
    )
    assert 9696 in {port.port for port in state.opened_ports}
    assert state.unit_status == testing.ActiveStatus()


def test_the_user_exists_in_the_image(prowlarr: Prowlarr) -> None:
    prowlarr.reconcile(prowlarr.state())

    me = os.getuid()
    assert f":{me}:{me}:" in (prowlarr.folders["etc"] / "passwd").read_text()
    assert f":{me}:" in (prowlarr.folders["etc"] / "group").read_text()


def test_config_that_is_the_app_users_is_left_alone(prowlarr: Prowlarr) -> None:
    prowlarr.reconcile(prowlarr.state())

    assert not [c for c in prowlarr.commands("prowlarr") if c[0] == "chown"]


def test_config_is_handed_to_the_app_user(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    other = os.getuid() + 1
    prowlarr = Prowlarr(tmp_path, monkeypatch, uid=other)

    prowlarr.reconcile(prowlarr.state())

    assert ["chown", "-R", f"{other}:{other}", "/config"] in prowlarr.commands("prowlarr")


def test_user_settings_in_config_xml_survive(prowlarr: Prowlarr) -> None:
    (prowlarr.folders["config"] / "config.xml").write_text(
        "<Config>\n  <AuthenticationMethod>Forms</AuthenticationMethod>\n"
        "  <ApiKey>old</ApiKey>\n  <Branch>develop</Branch>\n</Config>\n"
    )

    state = prowlarr.reconcile(prowlarr.state())

    assert prowlarr.setting("AuthenticationMethod") == "Forms"
    assert prowlarr.setting("Branch") == "develop"
    assert prowlarr.setting("ApiKey") == api_key(state)


def test_log_level_follows_the_config(prowlarr: Prowlarr) -> None:
    prowlarr.reconcile(prowlarr.state(config={"log-level": "debug"}))

    assert prowlarr.setting("LogLevel") == "debug"


def test_exporter_reads_prowlarr_with_the_key(prowlarr: Prowlarr) -> None:
    state = prowlarr.reconcile(prowlarr.state())

    service = layer(state, "scraparr").services["scraparr"]
    assert service.command == "python -um scraparr.scraparr"
    assert service.environment["PROWLARR_URL"] == "http://localhost:9696"
    assert service.environment["PROWLARR_API_KEY"] == api_key(state)
    assert service.environment["PROWLARR_DETAILED"] == "true"


def test_second_hook_restarts_nothing_and_changes_nothing_in_prowlarr(prowlarr: Prowlarr) -> None:
    state = prowlarr.reconcile(prowlarr.state())
    config, generation = (
        prowlarr.config_xml(),
        prowlarr.kube.statefulset()["metadata"]["generation"],
    )
    writes = list(prowlarr.prowlarr.writes)

    prowlarr.reconcile(state)

    assert prowlarr.config_xml() == config
    assert prowlarr.kube.statefulset()["metadata"]["generation"] == generation
    assert prowlarr.prowlarr.writes == writes


def test_second_hook_writes_nothing_to_applications_and_the_proxy(prowlarr: Prowlarr) -> None:
    relation, secret = radarr()
    state = prowlarr.reconcile(prowlarr.state(relation, flaresolverr(), secrets={secret}))
    writes = list(prowlarr.prowlarr.writes)

    prowlarr.reconcile(state)

    assert prowlarr.prowlarr.writes == writes


# --- ingress and URL base


def test_url_base_follows_the_ingress(prowlarr: Prowlarr) -> None:
    relation, secret = radarr()

    state = prowlarr.reconcile(prowlarr.state(ingress(), relation, secrets={secret}))

    assert prowlarr.setting("UrlBase") == "/media-prowlarr"
    assert layer(state).checks["prowlarr-ready"].http == {
        "url": "http://localhost:9696/media-prowlarr/ping"
    }
    assert published(state, relation)["base_path"] == "/media-prowlarr"
    assert layer(state, "scraparr").services["scraparr"].environment["PROWLARR_URL"] == (
        "http://localhost:9696"
    )


def test_ingress_at_the_root_means_no_url_base(prowlarr: Prowlarr) -> None:
    prowlarr.reconcile(prowlarr.state(ingress("http://prowlarr.example.com/")))

    assert prowlarr.setting("UrlBase") is None


def test_url_base_change_restarts_prowlarr(prowlarr: Prowlarr) -> None:
    state = prowlarr.reconcile(prowlarr.state())
    before = layer(state).services["prowlarr"].environment

    state = prowlarr.reconcile(replace(state, relations={*state.relations, ingress()}))

    assert layer(state).services["prowlarr"].environment != before
    assert state.unit_status == testing.ActiveStatus()


# --- applications


def applications(prowlarr: Prowlarr) -> dict[str, dict[str, Any]]:
    found = {}
    for application in prowlarr.prowlarr.applications.values():
        fields = {field["name"]: field["value"] for field in application["fields"]}
        found[application["name"]] = {
            "implementation": application["implementation"],
            "syncLevel": application["syncLevel"],
            **fields,
        }
    return found


def test_related_media_managers_become_applications(prowlarr: Prowlarr) -> None:
    movies, movie_key = radarr()
    shows, show_key = sonarr()

    prowlarr.reconcile(prowlarr.state(movies, shows, secrets={movie_key, show_key}))

    assert applications(prowlarr) == {
        "radarr": {
            "implementation": "Radarr",
            "syncLevel": "fullSync",
            "prowlarrUrl": INTERNAL_URL,
            "baseUrl": f"http://radarr.{MODEL}.svc.cluster.local:7878/radarr",
            "apiKey": "radarrkey",
            "syncCategories": RADARR_CATEGORIES,
        },
        "sonarr": {
            "implementation": "Sonarr",
            "syncLevel": "fullSync",
            "prowlarrUrl": INTERNAL_URL,
            "baseUrl": f"http://sonarr.{MODEL}.svc.cluster.local:7878",
            "apiKey": "sonarrkey",
            "syncCategories": SONARR_CATEGORIES,
        },
    }
    assert all(
        a["configContract"].endswith("Settings") for a in prowlarr.prowlarr.applications.values()
    )


def test_sync_level_follows_the_config(prowlarr: Prowlarr) -> None:
    movies, movie_key = radarr()

    prowlarr.reconcile(
        prowlarr.state(movies, secrets={movie_key}, config={"sync-level": "add-remove-only"})
    )

    assert applications(prowlarr)["radarr"]["syncLevel"] == "addOnly"


def test_a_changed_application_is_updated_and_a_departed_one_removed(prowlarr: Prowlarr) -> None:
    movies, movie_key = radarr()
    shows, show_key = sonarr()
    state = prowlarr.reconcile(prowlarr.state(movies, shows, secrets={movie_key, show_key}))

    moved, new_key = radarr(key="rotated")
    moved = replace(moved, id=movies.id)
    prowlarr.reconcile(replace(state, relations={moved}, secrets={*state.secrets, new_key}))

    assert set(applications(prowlarr)) == {"radarr"}
    assert applications(prowlarr)["radarr"]["apiKey"] == "rotated"


def test_removing_the_last_application_removes_it_from_prowlarr(prowlarr: Prowlarr) -> None:
    movies, movie_key = radarr()
    state = prowlarr.reconcile(prowlarr.state(movies, secrets={movie_key}))

    prowlarr.reconcile(replace(state, relations=set()))

    assert applications(prowlarr) == {}


def test_an_application_with_unreadable_data_is_kept(prowlarr: Prowlarr) -> None:
    movies, movie_key = radarr()
    shows, show_key = sonarr()
    state = prowlarr.reconcile(prowlarr.state(movies, shows, secrets={movie_key, show_key}))

    broken = replace(shows, remote_app_data={"config": "{not json"})
    prowlarr.reconcile(replace(state, relations={movies, broken}))

    assert set(applications(prowlarr)) == {"radarr", "sonarr"}


# --- FlareSolverr


def proxies(prowlarr: Prowlarr) -> list[dict[str, Any]]:
    tags = {tag["id"]: tag["label"] for tag in prowlarr.prowlarr.tags}
    return [
        {
            "implementation": proxy["implementation"],
            "host": {f["name"]: f["value"] for f in proxy["fields"]}["host"],
            "tags": [tags[tag] for tag in proxy["tags"]],
        }
        for proxy in prowlarr.prowlarr.proxies.values()
    ]


def test_flaresolverr_becomes_a_tagged_proxy(prowlarr: Prowlarr) -> None:
    prowlarr.reconcile(prowlarr.state(flaresolverr()))

    assert proxies(prowlarr) == [
        {
            "implementation": "FlareSolverr",
            "host": f"http://flaresolverr.{MODEL}.svc.cluster.local:8191",
            "tags": ["flaresolverr"],
        }
    ]


def test_a_moved_flaresolverr_is_updated_in_place(prowlarr: Prowlarr) -> None:
    relation = flaresolverr()
    state = prowlarr.reconcile(prowlarr.state(relation))
    before = list(prowlarr.prowlarr.proxies)

    moved = replace(relation, remote_app_data={"config": '{"url": "http://flare:9000"}'})
    prowlarr.reconcile(replace(state, relations={moved}))

    assert [p["host"] for p in proxies(prowlarr)] == ["http://flare:9000"]
    assert list(prowlarr.prowlarr.proxies) == before


def test_a_refused_update_recreates_the_proxy(prowlarr: Prowlarr) -> None:
    relation = flaresolverr()
    state = prowlarr.reconcile(prowlarr.state(relation))
    before = list(prowlarr.prowlarr.proxies)
    prowlarr.prowlarr.refuse_proxy_updates = True

    moved = replace(relation, remote_app_data={"config": '{"url": "http://flare:9000"}'})
    prowlarr.reconcile(replace(state, relations={moved}))

    assert proxies(prowlarr) == [
        {"implementation": "FlareSolverr", "host": "http://flare:9000", "tags": ["flaresolverr"]}
    ]
    assert list(prowlarr.prowlarr.proxies) != before


def test_a_refused_update_is_tried_once(prowlarr: Prowlarr) -> None:
    relation = flaresolverr()
    state = prowlarr.reconcile(prowlarr.state(relation))
    prowlarr.prowlarr.refuse_proxy_updates = True

    moved = replace(relation, remote_app_data={"config": '{"url": "http://flare:9000"}'})
    prowlarr.reconcile(replace(state, relations={moved}))

    assert prowlarr.prowlarr.proxy_update_attempts == 1


def test_removing_flaresolverr_removes_the_proxy(prowlarr: Prowlarr) -> None:
    state = prowlarr.reconcile(prowlarr.state(flaresolverr()))

    prowlarr.reconcile(replace(state, relations=set()))

    assert proxies(prowlarr) == []


def test_a_proxy_added_by_hand_is_not_touched_without_flaresolverr(prowlarr: Prowlarr) -> None:
    prowlarr.prowlarr.proxies[99] = {
        "id": 99,
        "name": "Mine",
        "implementation": "Http",
        "configContract": "HttpSettings",
        "fields": [{"name": "host", "value": "proxy.example.com"}],
        "tags": [],
    }

    prowlarr.reconcile(prowlarr.state())

    assert list(prowlarr.prowlarr.proxies) == [99]


# --- what Prowlarr tells related apps


def test_tells_media_managers_about_itself(prowlarr: Prowlarr) -> None:
    movies, movie_key = radarr()

    state = prowlarr.reconcile(prowlarr.state(movies, secrets={movie_key}))

    secret = next(s for s in state.secrets if s.label == "api-key")
    assert published(state, movies) == {
        "api_url": INTERNAL_URL,
        "api_key_secret_id": secret.id,
        "indexer": "prowlarr",
        "base_path": "/prowlarr",
    }
    assert movies.id in secret.remote_grants


def test_tells_crowsnest_where_its_topology_is(prowlarr: Prowlarr) -> None:
    crowsnest = testing.Relation("crowsnest", remote_app_name="crowsnest")

    state = prowlarr.reconcile(prowlarr.state(crowsnest))

    assert published(state, crowsnest) == {
        "topology_url": f"http://prowlarr.{MODEL}.svc.cluster.local:9099/metrics",
        "app_name": "prowlarr",
        "model_name": MODEL,
    }


def test_relation_metrics_show_what_is_bound(prowlarr: Prowlarr) -> None:
    movies, movie_key = radarr()
    prowlarr.reconcile(prowlarr.state(movies, flaresolverr(), secrets={movie_key}))

    metrics = prowlarr.served_metrics()
    bound = 'charmarr_relation_bound{relation="%s",role="%s",required="false"} %d'
    assert bound % ("media-indexer", "provides", 1) in metrics
    assert bound % ("flaresolverr", "requires", 1) in metrics
    assert bound % ("vpn-gateway", "requires", 0) in metrics
    assert (
        'charmarr_relation_edge{relation="media-indexer",from_app="radarr",to_app="prowlarr"} 1'
        in metrics
    )


# --- VPN


def test_vpn_routes_the_pod_through_the_gateway(prowlarr: Prowlarr) -> None:
    gateway = vpn()

    state = prowlarr.reconcile(prowlarr.state(gateway))

    assert published(state, gateway) == {"instance_name": "prowlarr"}
    settings = prowlarr.kube.cluster.objects["ConfigMap", "prowlarr-gateway-client-config"]
    assert settings["data"]["settings.sh"] == "\n".join(
        [
            'K8S_DNS_IPS="10.152.183.10"',
            'NOT_ROUTED_TO_GATEWAY_CIDRS="10.1.0.0/16 10.152.183.0/24"',
            'VXLAN_ID="42"',
            'VXLAN_IP_NETWORK="172.16.0"',
            'VXLAN_PORT="4790"',
        ]
    )
    pod = prowlarr.kube.pod_spec()
    assert [c["name"] for c in pod["initContainers"]] == ["vpn-route-init"]
    assert prowlarr.kube.container("vpn-route-sidecar")
    assert any(v["name"] == "pod-gateway-config" for v in pod["volumes"])


def test_vpn_removed_takes_the_routes_away(prowlarr: Prowlarr) -> None:
    state = prowlarr.reconcile(prowlarr.state(vpn()))

    prowlarr.reconcile(replace(state, relations=set()))

    pod = prowlarr.kube.pod_spec()
    assert not pod.get("initContainers")
    assert prowlarr.kube.container("vpn-route-sidecar") is None
    assert ("ConfigMap", "prowlarr-gateway-client-config") not in prowlarr.kube.cluster.objects


def test_waits_while_the_vpn_is_down(prowlarr: Prowlarr) -> None:
    state = prowlarr.reconcile(prowlarr.state(vpn(connected=False)))

    assert state.unit_status == testing.WaitingStatus("Waiting for VPN connection")


# --- other units and missing pieces


def test_other_units_only_register_the_readiness_check(prowlarr: Prowlarr) -> None:
    state = prowlarr.reconcile(prowlarr.state(leader=False))

    assert "prowlarr-ready" in layer(state).checks
    assert not layer(state).services
    assert not state.secrets
    assert state.unit_status == testing.WaitingStatus("Standby (non-leader)")


def test_scaling_blocks_the_other_units(prowlarr: Prowlarr) -> None:
    state = prowlarr.reconcile(prowlarr.state(leader=False, planned_units=2))

    assert state.unit_status == testing.BlockedStatus(
        "Scaling not supported - only leader runs workload"
    )


def test_without_pebble_it_waits(prowlarr: Prowlarr) -> None:
    state = prowlarr.reconcile(prowlarr.state(containers=prowlarr.containers(can_connect=False)))

    assert state.unit_status == testing.WaitingStatus("Waiting for container prowlarr")


def test_waits_for_prowlarr_to_answer(prowlarr: Prowlarr) -> None:
    prowlarr.prowlarr.up = False
    movies, movie_key = radarr()

    state = prowlarr.reconcile(prowlarr.state(movies, flaresolverr(), secrets={movie_key}))

    assert state.unit_status == testing.WaitingStatus("Waiting for workload")
    assert prowlarr.prowlarr.applications == {}
    assert prowlarr.prowlarr.proxies == {}


# --- API key


def test_rotation_replaces_the_key_everywhere_and_forces_an_indexer_sync(
    prowlarr: Prowlarr,
) -> None:
    movies, movie_key = radarr()
    state = prowlarr.reconcile(prowlarr.state(movies, secrets={movie_key}))
    old = api_key(state)
    secret = next(s for s in state.secrets if s.label == "api-key")
    synced = prowlarr.prowlarr.forced_syncs

    state = prowlarr.run(prowlarr.ctx.on.secret_rotate(secret), state)
    state = prowlarr.reconcile(state)

    new = api_key(state)
    assert new != old
    assert prowlarr.setting("ApiKey") == new
    assert layer(state, "scraparr").services["scraparr"].environment["PROWLARR_API_KEY"] == new
    assert prowlarr.prowlarr.forced_syncs == synced + 1
    assert state.unit_status == testing.ActiveStatus()

    prowlarr.reconcile(state)
    assert prowlarr.prowlarr.forced_syncs == synced + 1


def test_a_rotated_key_is_not_forced_while_prowlarr_is_down(prowlarr: Prowlarr) -> None:
    state = prowlarr.reconcile(prowlarr.state())
    secret = next(s for s in state.secrets if s.label == "api-key")
    synced = prowlarr.prowlarr.forced_syncs
    prowlarr.prowlarr.up = False

    state = prowlarr.run(prowlarr.ctx.on.secret_rotate(secret), state)
    state = prowlarr.reconcile(state)
    assert prowlarr.prowlarr.forced_syncs == synced

    prowlarr.prowlarr.up = True
    prowlarr.reconcile(state)
    assert prowlarr.prowlarr.forced_syncs == synced + 1


def test_rotation_policy_follows_the_config(prowlarr: Prowlarr) -> None:
    state = prowlarr.reconcile(prowlarr.state(config={"api-key-rotation": "monthly"}))

    secret = next(s for s in state.secrets if s.label == "api-key")
    assert secret.rotate == ops.SecretRotate.MONTHLY
