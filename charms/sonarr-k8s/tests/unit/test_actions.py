# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from dataclasses import replace

import pytest
from conftest import Sonarr, api_key, storage
from ops import testing
from test_charm import write_template


def test_rotate_api_key(sonarr: Sonarr) -> None:
    state = sonarr.reconcile(sonarr.state(storage()))
    old = api_key(state)

    state = sonarr.run(sonarr.ctx.on.action("rotate-api-key"), state)

    assert api_key(state) != old
    assert sonarr.setting("ApiKey") == api_key(state)
    assert sonarr.ctx.action_results == {"result": "Done"}


def test_rotate_api_key_needs_the_leader(sonarr: Sonarr) -> None:
    with pytest.raises(testing.ActionFailed, match="only run on the leader"):
        sonarr.run(sonarr.ctx.on.action("rotate-api-key"), sonarr.state(storage(), leader=False))


def test_rotate_api_key_without_pebble_writes_the_key_later(sonarr: Sonarr) -> None:
    state = sonarr.reconcile(sonarr.state(storage()))
    old = api_key(state)
    offline = replace(state, containers=sonarr.containers(can_connect=False))

    state = sonarr.run(sonarr.ctx.on.action("rotate-api-key"), offline)
    assert api_key(state) != old
    assert sonarr.setting("ApiKey") == old
    assert sonarr.ctx.action_results == {
        "result": "Done, still open: Waiting for container sonarr; Waiting for workload"
    }

    sonarr.reconcile(replace(state, containers=sonarr.containers()))
    assert sonarr.setting("ApiKey") == api_key(state)


def test_sync_trash_profiles(sonarr: Sonarr) -> None:
    write_template(sonarr, "anime-remux-1080p")
    state = sonarr.reconcile(sonarr.state(storage(), config={"variant": "anime"}))
    synced = sonarr.commands("recyclarr").count(["/app/recyclarr/recyclarr", "sync"])

    sonarr.run(sonarr.ctx.on.action("sync-trash-profiles"), state)

    assert sonarr.commands("recyclarr").count(["/app/recyclarr/recyclarr", "sync"]) == synced + 1
    assert sonarr.ctx.action_results == {"result": "Done"}


def test_sync_trash_profiles_without_profiles_fails(sonarr: Sonarr) -> None:
    state = sonarr.reconcile(sonarr.state(storage()))

    with pytest.raises(testing.ActionFailed, match="Nothing to run"):
        sonarr.run(sonarr.ctx.on.action("sync-trash-profiles"), state)


def test_sync_trash_profiles_before_sonarr_runs_says_when(sonarr: Sonarr) -> None:
    state = sonarr.state(storage(), config={"variant": "anime"})

    sonarr.run(sonarr.ctx.on.action("sync-trash-profiles"), state)

    assert sonarr.ctx.action_results == {
        "result": "Will run as soon as possible: Waiting for workload; Waiting for the pod to restart"
    }


def test_sync_trash_profiles_needs_the_leader(sonarr: Sonarr) -> None:
    state = replace(sonarr.state(storage()), leader=False)

    with pytest.raises(testing.ActionFailed, match="only run on the leader"):
        sonarr.run(sonarr.ctx.on.action("sync-trash-profiles"), state)
