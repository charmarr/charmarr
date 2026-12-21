# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from dataclasses import replace

import pytest
from conftest import Radarr, api_key, storage
from ops import testing
from test_charm import write_template


def test_rotate_api_key(radarr: Radarr) -> None:
    state = radarr.reconcile(radarr.state(storage()))
    old = api_key(state)

    state = radarr.run(radarr.ctx.on.action("rotate-api-key"), state)

    assert api_key(state) != old
    assert radarr.setting("ApiKey") == api_key(state)
    assert radarr.ctx.action_results == {"result": "Done"}


def test_rotate_api_key_needs_the_leader(radarr: Radarr) -> None:
    with pytest.raises(testing.ActionFailed, match="only run on the leader"):
        radarr.run(radarr.ctx.on.action("rotate-api-key"), radarr.state(storage(), leader=False))


def test_rotate_api_key_without_pebble_writes_the_key_later(radarr: Radarr) -> None:
    state = radarr.reconcile(radarr.state(storage()))
    old = api_key(state)
    offline = replace(state, containers=radarr.containers(can_connect=False))

    state = radarr.run(radarr.ctx.on.action("rotate-api-key"), offline)
    assert api_key(state) != old
    assert radarr.setting("ApiKey") == old
    assert radarr.ctx.action_results == {
        "result": "Done, still open: Waiting for container radarr; Waiting for workload"
    }

    radarr.reconcile(replace(state, containers=radarr.containers()))
    assert radarr.setting("ApiKey") == api_key(state)


def test_sync_trash_profiles(radarr: Radarr) -> None:
    write_template(radarr, "anime-remux-1080p")
    state = radarr.reconcile(radarr.state(storage(), config={"variant": "anime"}))
    synced = radarr.commands("recyclarr").count(["/app/recyclarr/recyclarr", "sync"])

    radarr.run(radarr.ctx.on.action("sync-trash-profiles"), state)

    assert radarr.commands("recyclarr").count(["/app/recyclarr/recyclarr", "sync"]) == synced + 1
    assert radarr.ctx.action_results == {"result": "Done"}


def test_sync_trash_profiles_without_profiles_fails(radarr: Radarr) -> None:
    state = radarr.reconcile(radarr.state(storage()))

    with pytest.raises(testing.ActionFailed, match="Nothing to run"):
        radarr.run(radarr.ctx.on.action("sync-trash-profiles"), state)


def test_sync_trash_profiles_before_radarr_runs_says_when(radarr: Radarr) -> None:
    state = radarr.state(storage(), config={"variant": "anime"})

    radarr.run(radarr.ctx.on.action("sync-trash-profiles"), state)

    assert radarr.ctx.action_results == {
        "result": "Will run as soon as possible: Waiting for workload; Waiting for the pod to restart"
    }


def test_sync_trash_profiles_needs_the_leader(radarr: Radarr) -> None:
    state = replace(radarr.state(storage()), leader=False)

    with pytest.raises(testing.ActionFailed, match="only run on the leader"):
        radarr.run(radarr.ctx.on.action("sync-trash-profiles"), state)
