# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""What Seerr, the cluster and Juju look like after a hook."""

import json
import os
from dataclasses import replace
from pathlib import Path
from typing import Any

import ops
import pytest
from arrna.handlers import RESTART_KEY
from conftest import (
    MODEL,
    Seerr,
    api_key,
    manager,
    media_server,
    published,
    with_,
)
from ops import testing

SETUP_IN_UI = testing.WaitingStatus("Complete setup in web UI")


def plan(state: testing.State) -> ops.pebble.Plan:
    return state.get_container("seerr").plan


def running(state: testing.State) -> bool:
    status = state.get_container("seerr").service_statuses.get("seerr")
    return status == ops.pebble.ServiceStatus.ACTIVE


def without(state: testing.State, endpoint: str) -> set[testing.RelationBase]:
    return {r for r in state.relations if r.endpoint != endpoint}


def without_app(state: testing.State, app: str) -> set[testing.RelationBase]:
    return {r for r in state.relations if getattr(r, "remote_app_name", "") != app}


def deploy(app: Seerr, *items: Any, **changes: Any) -> testing.State:
    return app.reconcile(with_(app.state(**changes), *items))


def jellyfin(app: Seerr, *libraries: str) -> tuple[testing.Relation, testing.Secret | None]:
    app.seerr.jellyfin_users[("charmarr", "pw")] = True
    app.seerr.jellyfin_libraries = [{"id": i, "name": f"lib {i}"} for i in libraries]
    return media_server("jellyfin")


def servers(app: Seerr, kind: str) -> dict[str, dict[str, Any]]:
    return {s["name"]: s for s in app.seerr.servers[kind]}


# --- the app


def test_first_hooks_run_seerr(seerr_app: Seerr) -> None:
    state = deploy(seerr_app)

    service = plan(state).services["seerr"]
    assert service.command == "/usr/local/bin/node /app/dist/index.js"
    assert (service.user_id, service.group_id) == (os.getuid(), os.getgid())
    assert service.working_dir == "/app"
    assert service.environment["HOME"] == "/app/config"
    assert service.environment["LOG_LEVEL"] == "INFO"
    assert service.environment["NODE_ENV"] == "production"
    assert plan(state).checks["seerr-ready"].http == {"url": "http://localhost:5055/api/v1/status"}
    assert running(state)
    assert {5055, 9099} <= {port.port for port in state.opened_ports}
    assert state.unit_status == SETUP_IN_UI


def test_log_level_follows_the_config(seerr_app: Seerr) -> None:
    state = deploy(seerr_app, config={"log-level": "debug"})

    assert plan(state).services["seerr"].environment["LOG_LEVEL"] == "DEBUG"


def test_a_bad_log_level_blocks(seerr_app: Seerr) -> None:
    state = seerr_app.reconcile(seerr_app.state(config={"log-level": "loud"}))

    assert state.unit_status.name == "blocked"
    assert "log-level" in state.unit_status.message
    assert not plan(state).services


def test_config_is_handed_to_the_app_user(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    other = os.getuid() + 1
    app = Seerr(tmp_path, monkeypatch, uid=other)

    state = app.reconcile(app.state())

    assert ["chown", "-R", f"{other}:{other}", "/app/config"] in app.commands("seerr")
    service = plan(state).services["seerr"]
    assert (service.user_id, service.group_id) == (other, other)


def test_a_second_hook_writes_nothing(seerr_app: Seerr) -> None:
    relation, shared = manager()
    server, login = jellyfin(seerr_app, "a")
    state = deploy(seerr_app, (relation, shared), (server, login))
    settings, writes = seerr_app.seerr.settings, list(seerr_app.seerr.writes)
    generation = seerr_app.kube.statefulset()["metadata"]["generation"]

    seerr_app.reconcile(state)

    assert seerr_app.seerr.settings == settings
    assert seerr_app.seerr.writes == writes
    assert seerr_app.kube.statefulset()["metadata"]["generation"] == generation


def test_waits_for_seerr_to_answer(seerr_app: Seerr) -> None:
    state = seerr_app.hook(seerr_app.state())

    assert state.unit_status == testing.WaitingStatus("Waiting for workload")
    assert not [s for s in state.secrets if s.label == "api-key"]


# --- the API key


def test_the_key_seerr_made_is_adopted(seerr_app: Seerr) -> None:
    state = deploy(seerr_app)

    assert api_key(state) == seerr_app.seerr.key_in_file
    assert seerr_app.seerr.writes == []


def test_the_key_is_adopted_once_and_juju_owns_it_after(seerr_app: Seerr) -> None:
    state = deploy(seerr_app)
    owned = api_key(state)
    settings = seerr_app.seerr.settings
    settings["main"]["apiKey"] = "changed-in-seerr"
    (seerr_app.config / "settings.json").write_text(json.dumps(settings))

    state = seerr_app.reconcile(state)

    assert api_key(state) == owned
    assert seerr_app.seerr.key_in_file == owned
    # The service picked the key up by restarting.
    assert seerr_app.seerr.key == owned


def test_other_settings_survive_the_key_being_put_back(seerr_app: Seerr) -> None:
    state = deploy(seerr_app)
    settings = seerr_app.seerr.settings
    settings["main"]["apiKey"] = "changed"
    settings["main"]["applicationTitle"] = "Mine"
    (seerr_app.config / "settings.json").write_text(json.dumps(settings))

    seerr_app.reconcile(state)

    assert seerr_app.seerr.settings["main"]["applicationTitle"] == "Mine"


def test_the_service_restarts_for_a_new_key(seerr_app: Seerr) -> None:
    state = deploy(seerr_app)
    before = plan(state).services["seerr"].environment[RESTART_KEY]

    state = seerr_app.run(seerr_app.ctx.on.action("rotate-api-key"), state)

    assert plan(state).services["seerr"].environment[RESTART_KEY] != before


def test_the_rotation_policy_follows_the_config(seerr_app: Seerr) -> None:
    state = deploy(seerr_app, config={"api-key-rotation": "monthly"})

    owned = next(s for s in state.secrets if s.label == "api-key")
    assert owned.rotate == ops.SecretRotate.MONTHLY


def test_rotating_makes_a_new_key_that_seerr_uses(seerr_app: Seerr) -> None:
    relation, shared = manager()
    state = deploy(seerr_app, media_server("plex", None))
    seerr_app.seerr.set_up_by_hand("plex")
    state = seerr_app.reconcile(with_(state, (relation, shared)))
    old = api_key(state)

    state = seerr_app.run(seerr_app.ctx.on.action("rotate-api-key"), state)

    new = api_key(state)
    assert new != old
    assert seerr_app.seerr.key_in_file == new
    assert seerr_app.seerr.key == new
    # Seerr is restarting to pick the key up.
    assert seerr_app.ctx.action_results["result"].startswith("Done")  # type: ignore[index]
    state = seerr_app.reconcile(state)
    assert api_key(state) == new
    assert state.unit_status == testing.ActiveStatus()
    assert servers(seerr_app, "radarr")["radarr"]["apiKey"] == "radarr-key"


def test_a_scheduled_rotation_does_the_same(seerr_app: Seerr) -> None:
    state = deploy(seerr_app)
    old = api_key(state)
    owned = next(s for s in state.secrets if s.label == "api-key")

    state = seerr_app.run(seerr_app.ctx.on.secret_rotate(owned), state)

    assert api_key(state) != old
    assert seerr_app.seerr.key_in_file == api_key(state)


def test_rotating_before_seerr_made_a_key_fails(seerr_app: Seerr) -> None:
    state = seerr_app.state()

    with pytest.raises(testing.ActionFailed, match="Did not rotate api-key"):
        seerr_app.run(seerr_app.ctx.on.action("rotate-api-key"), state)


def test_rotating_is_for_the_leader(seerr_app: Seerr) -> None:
    state = seerr_app.state(leader=False)

    with pytest.raises(testing.ActionFailed, match="leader"):
        seerr_app.run(seerr_app.ctx.on.action("rotate-api-key"), state)


# --- first-run setup


def test_setup_against_jellyfin_needs_nobody(seerr_app: Seerr) -> None:
    server, login = jellyfin(seerr_app, "a", "b")

    state = deploy(seerr_app, (server, login))

    assert seerr_app.seerr.initialized
    assert seerr_app.seerr.admin == "charmarr"
    assert seerr_app.seerr.settings["main"]["mediaServerType"] == 2
    assert seerr_app.seerr.enabled == ["a", "b"]
    assert state.unit_status == testing.ActiveStatus()


def test_setup_against_jellyfin_without_libraries(seerr_app: Seerr) -> None:
    server, login = jellyfin(seerr_app)

    state = deploy(seerr_app, (server, login))

    assert seerr_app.seerr.initialized
    assert seerr_app.seerr.enabled == []
    assert state.unit_status == testing.ActiveStatus()


def test_setup_waits_for_jellyfin_to_share_its_login(seerr_app: Seerr) -> None:
    server, _ = media_server("jellyfin", None)

    state = deploy(seerr_app, (server, None))

    assert not seerr_app.seerr.initialized
    assert seerr_app.seerr.writes == []
    assert state.unit_status == SETUP_IN_UI


def test_setup_with_a_login_jellyfin_refuses_is_reported(seerr_app: Seerr) -> None:
    server, login = media_server("jellyfin", ("charmarr", "wrong"))
    state = with_(seerr_app.state(), (server, login))
    for _ in range(4):
        state = seerr_app.hook(state)

    assert not seerr_app.seerr.initialized
    assert state.unit_status == testing.WaitingStatus("POST /auth/jellyfin answered 401")


def test_an_interrupted_setup_continues_without_a_second_login(seerr_app: Seerr) -> None:
    server, login = jellyfin(seerr_app, "a")
    seerr_app.seerr.fail_on = "/settings/initialize"
    state = with_(seerr_app.state(), (server, login))
    for _ in range(4):
        state = seerr_app.hook(state)
    assert not seerr_app.seerr.initialized
    logins = seerr_app.seerr.calls.count(("POST", "/auth/jellyfin"))

    seerr_app.seerr.fail_on = None
    state = seerr_app.reconcile(state)

    assert seerr_app.seerr.initialized
    assert seerr_app.seerr.calls.count(("POST", "/auth/jellyfin")) == logins
    assert state.unit_status == testing.ActiveStatus()


def test_setup_against_plex_stays_with_a_person(seerr_app: Seerr) -> None:
    server, _ = media_server("plex", None)
    relation, shared = manager()

    state = deploy(seerr_app, (server, None), (relation, shared))

    assert state.unit_status == SETUP_IN_UI
    assert seerr_app.seerr.writes == []

    seerr_app.seerr.set_up_by_hand("plex")
    state = seerr_app.reconcile(state)

    assert state.unit_status == testing.ActiveStatus()
    assert list(servers(seerr_app, "radarr")) == ["radarr"]


def test_nothing_is_set_up_by_the_charm_after_a_person_finished(seerr_app: Seerr) -> None:
    server, login = jellyfin(seerr_app, "a")
    state = deploy(seerr_app)
    seerr_app.seerr.set_up_by_hand("jellyfin", admin="person")

    state = seerr_app.reconcile(with_(state, (server, login)))

    assert seerr_app.seerr.admin == "person"
    assert seerr_app.seerr.writes == []
    assert state.unit_status == testing.ActiveStatus()


@pytest.mark.parametrize(("done", "related"), [("plex", "jellyfin"), ("jellyfin", "plex")])
def test_a_different_media_server_after_setup_blocks(
    seerr_app: Seerr, done: str, related: str
) -> None:
    state = deploy(seerr_app)
    seerr_app.seerr.set_up_by_hand(done)
    relation, shared = manager()
    server, login = (
        jellyfin(seerr_app, "a") if related == "jellyfin" else media_server("plex", None)
    )

    state = seerr_app.reconcile(with_(state, (server, login), (relation, shared)))

    assert state.unit_status == testing.BlockedStatus(
        f"Set up against {done}, cannot switch to {related}"
    )
    assert seerr_app.seerr.writes == []
    assert seerr_app.seerr.servers["radarr"] == []
    assert running(state)


def test_the_original_media_server_unblocks_it(seerr_app: Seerr) -> None:
    state = deploy(seerr_app)
    seerr_app.seerr.set_up_by_hand("plex")
    server, login = jellyfin(seerr_app, "a")
    blocked = seerr_app.reconcile(with_(state, (server, login)))
    assert blocked.unit_status.name == "blocked"
    relation, shared = manager()

    state = with_(
        replace(blocked, relations=without(blocked, "media-server")),
        media_server("plex", None),
        (relation, shared),
    )
    state = seerr_app.reconcile(state)

    assert state.unit_status == testing.ActiveStatus()
    assert list(servers(seerr_app, "radarr")) == ["radarr"]


def test_no_media_server_means_no_conflict(seerr_app: Seerr) -> None:
    state = deploy(seerr_app)
    seerr_app.seerr.set_up_by_hand("plex")

    state = seerr_app.reconcile(state)

    assert state.unit_status == testing.ActiveStatus()


# --- the media managers


def ready(app: Seerr, *items: Any) -> testing.State:
    """Set up by a person against Plex, so only the managers are in play."""
    state = deploy(app)
    app.seerr.set_up_by_hand("plex")
    return app.reconcile(with_(state, *items))


def test_a_media_manager_becomes_a_server(seerr_app: Seerr) -> None:
    relation, shared = manager(base_path="/radarr")

    ready(seerr_app, (relation, shared))

    assert servers(seerr_app, "radarr")["radarr"] == {
        "id": 1,
        "name": "radarr",
        "hostname": f"radarr.{MODEL}.svc.cluster.local",
        "port": 7878,
        "apiKey": "radarr-key",
        "useSsl": False,
        "is4k": False,
        "isAnime": False,
        "activeDirectory": "/data/media/movies",
        "activeProfileId": 1,
        "activeProfileName": "Any",
        "minimumAvailability": "released",
        "isDefault": True,
        "enableScan": True,
        "enableAutomaticSearch": True,
        "externalUrl": "",
        "baseUrl": "/radarr",
    }


def test_sonarr_gets_season_folders(seerr_app: Seerr) -> None:
    ready(seerr_app, manager("sonarr", folder="/data/media/tv"))

    assert servers(seerr_app, "sonarr")["sonarr"]["enableSeasonFolders"] is True
    assert "enableSeasonFolders" not in servers(seerr_app, "radarr")


def test_servers_are_not_added_before_setup_is_done(seerr_app: Seerr) -> None:
    state = deploy(seerr_app, manager())

    assert seerr_app.seerr.servers == {"radarr": [], "sonarr": []}
    assert state.unit_status == SETUP_IN_UI


def test_each_tier_has_one_default(seerr_app: Seerr) -> None:
    relations = [
        manager("radarr", "radarr"),
        manager("radarr", "radarr-second", folder="/data/media/movies-2"),
        manager("radarr", "radarr-4k", folder="/data/media/movies-4k", variant="4k"),
        manager("sonarr", "sonarr-anime", folder="/data/media/anime", variant="anime"),
    ]

    ready(seerr_app, *relations)

    radarr = servers(seerr_app, "radarr")
    assert {n: s["isDefault"] for n, s in radarr.items()} == {
        "radarr": True,
        "radarr-second": False,
        "radarr-4k": True,
    }
    assert radarr["radarr-4k"]["is4k"] is True
    sonarr = servers(seerr_app, "sonarr")["sonarr-anime"]
    assert (sonarr["isAnime"], sonarr["isDefault"]) == (True, True)


def test_a_server_without_quality_profiles_is_still_added(seerr_app: Seerr) -> None:
    ready(seerr_app, manager(profiles=()))

    server = servers(seerr_app, "radarr")["radarr"]
    assert (server["activeProfileId"], server["activeProfileName"]) == (None, "")


def test_the_default_profile_a_person_chose_is_kept(seerr_app: Seerr) -> None:
    state = ready(seerr_app, manager())
    chosen = servers(seerr_app, "radarr")["radarr"]
    chosen.update(activeProfileId=2, activeProfileName="HD-1080p", minimumAvailability="inCinemas")

    seerr_app.reconcile(state)

    kept = servers(seerr_app, "radarr")["radarr"]
    assert (kept["activeProfileId"], kept["activeProfileName"]) == (2, "HD-1080p")
    assert kept["minimumAvailability"] == "inCinemas"
    assert not [c for c in seerr_app.seerr.writes if c[0] == "PUT"]


def test_a_changed_manager_updates_its_server(seerr_app: Seerr) -> None:
    relation, shared = manager(key="first")
    state = ready(seerr_app, (relation, shared))
    assert servers(seerr_app, "radarr")["radarr"]["apiKey"] == "first"

    # The manager rotated its key, which is the same secret with new content.
    held = next(s for s in state.secrets if s.id == shared.id)
    rotated = replace(held, latest_content={"api-key": "second"})
    seerr_app.reconcile(replace(state, secrets={*(state.secrets - {held}), rotated}))

    assert servers(seerr_app, "radarr")["radarr"]["apiKey"] == "second"


def test_a_removed_manager_takes_its_server_away(seerr_app: Seerr) -> None:
    radarr, sonarr = manager("radarr"), manager("sonarr")
    state = ready(seerr_app, radarr, sonarr)

    seerr_app.reconcile(replace(state, relations=without_app(state, "radarr")))

    assert servers(seerr_app, "radarr") == {}
    assert list(servers(seerr_app, "sonarr")) == ["sonarr"]


def test_a_server_added_by_hand_is_removed(seerr_app: Seerr) -> None:
    state = ready(seerr_app, manager())
    seerr_app.seerr.servers["radarr"].append({"id": 99, "name": "mine", "is4k": False})

    seerr_app.reconcile(state)

    assert list(servers(seerr_app, "radarr")) == ["radarr"]


def test_nothing_is_removed_while_a_manager_has_not_published(seerr_app: Seerr) -> None:
    state = ready(seerr_app, manager())
    silent = testing.Relation("media-manager", remote_app_name="radarr-new")

    seerr_app.reconcile(replace(state, relations={*state.relations, silent}))

    assert list(servers(seerr_app, "radarr")) == ["radarr"]


def test_the_default_moves_when_the_default_server_goes(seerr_app: Seerr) -> None:
    first, second = manager("radarr", "radarr"), manager("radarr", "radarr-b", folder="/b")
    state = ready(seerr_app, first, second)

    seerr_app.reconcile(replace(state, relations=without_app(state, "radarr")))

    assert servers(seerr_app, "radarr")["radarr-b"]["isDefault"] is True


def test_one_failing_server_does_not_keep_the_others_out(seerr_app: Seerr) -> None:
    state = ready(seerr_app)
    seerr_app.seerr.fail_on = "/settings/sonarr"

    state = seerr_app.reconcile(with_(state, manager("sonarr"), manager("radarr")))

    assert list(servers(seerr_app, "radarr")) == ["radarr"]
    assert state.unit_status.name == "waiting"


# --- what Seerr tells related apps


def test_tells_the_media_managers_it_requests_from_them(seerr_app: Seerr) -> None:
    relation, shared = manager()

    state = deploy(seerr_app, (relation, shared))

    assert published(state, relation) == {"requester": "seerr", "instance_name": "seerr"}


def test_tells_crowsnest_where_its_topology_is(seerr_app: Seerr) -> None:
    crowsnest = testing.Relation("crowsnest", remote_app_name="crowsnest")

    state = deploy(seerr_app, crowsnest)

    assert published(state, crowsnest) == {
        "topology_url": f"http://seerr.{MODEL}.svc.cluster.local:9099/metrics",
        "app_name": "seerr",
        "model_name": MODEL,
    }


def test_relation_metrics_show_what_is_bound(seerr_app: Seerr) -> None:
    deploy(seerr_app, manager(), media_server("plex", None))

    metrics = seerr_app.served_metrics()
    bound = 'charmarr_relation_bound{relation="%s",role="%s",required="%s"} %d'
    assert bound % ("media-manager", "requires", "true", 1) in metrics
    assert bound % ("media-server", "requires", "true", 1) in metrics


def test_request_counts_are_exposed_once_seerr_is_set_up(seerr_app: Seerr) -> None:
    state = ready(seerr_app)
    seerr_app.reconcile(state)

    metrics = seerr_app.served_metrics()
    assert 'charmarr_requests_total{status="pending"} 2.0' in metrics
    assert 'charmarr_requests_total{status="available"} 7.0' in metrics


def test_no_request_counts_before_setup(seerr_app: Seerr) -> None:
    deploy(seerr_app)

    assert "charmarr_requests_total" not in seerr_app.served_metrics()


def test_a_non_leader_stands_by(seerr_app: Seerr) -> None:
    state = seerr_app.hook(seerr_app.state(leader=False))

    assert state.unit_status == testing.WaitingStatus("Standby (non-leader)")
    assert not plan(state).services
    assert plan(state).checks["seerr-ready"].http == {"url": "http://localhost:5055/api/v1/status"}


# --- import-config


def test_import_config_replaces_the_config_and_starts_seerr(seerr_app: Seerr) -> None:
    state = deploy(seerr_app)
    (seerr_app.config / "import.tgz").write_bytes(b"tarball")

    state = seerr_app.run(
        seerr_app.ctx.on.action("import-config", params={"path": "/app/config/import.tgz"}), state
    )

    commands = seerr_app.commands("seerr")
    assert ["mv", "/app/config/import.tgz", "/tmp/seerr-import.tgz"] in commands
    assert ["tar", "-xzf", "/tmp/seerr-import.tgz", "-C", "/app/config"] in commands
    assert ["chown", "-R", "1000:1000", "/app/config"] in commands
    assert running(state)
    assert "imported" in (seerr_app.ctx.action_results or {})["result"]


def test_import_config_checks_the_sha256(seerr_app: Seerr) -> None:
    (seerr_app.config / "import.tgz").write_bytes(b"tarball")
    sums = testing.Exec(
        ["sha256sum", "/app/config/import.tgz"], stdout="actualsha  /app/config/import.tgz\n"
    )
    container = testing.Container(
        "seerr",
        can_connect=True,
        mounts={"config": testing.Mount(location="/app/config", source=seerr_app.config)},
        execs={sums},
    )

    with pytest.raises(testing.ActionFailed, match="sha256 mismatch"):
        seerr_app.run(
            seerr_app.ctx.on.action(
                "import-config", params={"path": "/app/config/import.tgz", "sha256": "wrong"}
            ),
            seerr_app.state(containers={container}),
        )

    assert not [c for c in seerr_app.commands("seerr") if c[0] == "mv"]


def test_import_config_needs_a_tarball(seerr_app: Seerr) -> None:
    with pytest.raises(testing.ActionFailed, match="Tarball not found"):
        seerr_app.run(
            seerr_app.ctx.on.action("import-config", params={"path": "/app/config/none.tgz"}),
            seerr_app.state(),
        )


def test_import_config_is_for_the_leader(seerr_app: Seerr) -> None:
    with pytest.raises(testing.ActionFailed, match="leader"):
        seerr_app.run(
            seerr_app.ctx.on.action("import-config", params={"path": "/app/config/x.tgz"}),
            seerr_app.state(leader=False),
        )


def test_import_config_needs_pebble(seerr_app: Seerr) -> None:
    state = seerr_app.state(containers=seerr_app.containers(can_connect=False))

    with pytest.raises(testing.ActionFailed, match="Pebble"):
        seerr_app.run(
            seerr_app.ctx.on.action("import-config", params={"path": "/app/config/x.tgz"}), state
        )
