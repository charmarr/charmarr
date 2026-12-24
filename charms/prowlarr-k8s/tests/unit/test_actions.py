# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""What Prowlarr, the cluster and Juju look like after an action."""

from dataclasses import replace

import pytest
from conftest import Prowlarr, api_key, flaresolverr, radarr
from ops import testing


def test_rotate_api_key(prowlarr: Prowlarr) -> None:
    state = prowlarr.reconcile(prowlarr.state())
    old = api_key(state)

    state = prowlarr.run(prowlarr.ctx.on.action("rotate-api-key"), state)

    assert api_key(state) != old
    assert prowlarr.setting("ApiKey") == api_key(state)
    assert prowlarr.ctx.action_results == {"result": "API key rotated successfully"}


def test_rotate_api_key_pushes_the_new_key_to_the_apps(prowlarr: Prowlarr) -> None:
    movies, movie_key = radarr()
    state = prowlarr.reconcile(prowlarr.state(movies, secrets={movie_key}))
    synced = prowlarr.prowlarr.forced_syncs

    state = prowlarr.run(prowlarr.ctx.on.action("rotate-api-key"), state)
    prowlarr.reconcile(state)

    assert prowlarr.prowlarr.forced_syncs == synced + 1


def test_rotate_api_key_needs_the_leader(prowlarr: Prowlarr) -> None:
    with pytest.raises(testing.ActionFailed, match="only run on the leader"):
        prowlarr.run(prowlarr.ctx.on.action("rotate-api-key"), prowlarr.state(leader=False))


@pytest.mark.xfail(
    strict=True,
    reason="Today's action fails without Pebble. Now the secret rotates and the file follows",
)
def test_rotate_api_key_without_pebble_writes_the_key_later(prowlarr: Prowlarr) -> None:
    state = prowlarr.reconcile(prowlarr.state())
    old = api_key(state)
    offline = replace(state, containers=prowlarr.containers(can_connect=False))

    state = prowlarr.run(prowlarr.ctx.on.action("rotate-api-key"), offline)
    assert api_key(state) != old
    assert prowlarr.setting("ApiKey") == old

    prowlarr.reconcile(replace(state, containers=prowlarr.containers()))
    assert prowlarr.setting("ApiKey") == api_key(state)


def test_sync_indexers_applies_the_applications_and_forces_a_sync(prowlarr: Prowlarr) -> None:
    movies, movie_key = radarr()
    state = prowlarr.reconcile(prowlarr.state(movies, flaresolverr(), secrets={movie_key}))
    prowlarr.prowlarr.applications.clear()
    synced = prowlarr.prowlarr.forced_syncs

    prowlarr.run(prowlarr.ctx.on.action("sync-indexers"), state)

    assert [a["name"] for a in prowlarr.prowlarr.applications.values()] == ["radarr"]
    assert prowlarr.prowlarr.forced_syncs == synced + 1
    assert prowlarr.ctx.action_results == {"result": "Indexer sync triggered"}


def test_sync_indexers_needs_the_leader(prowlarr: Prowlarr) -> None:
    with pytest.raises(testing.ActionFailed, match="only run on the leader"):
        prowlarr.run(prowlarr.ctx.on.action("sync-indexers"), prowlarr.state(leader=False))


def test_sync_indexers_without_a_key_fails(prowlarr: Prowlarr) -> None:
    with pytest.raises(testing.ActionFailed, match="No API key"):
        prowlarr.run(prowlarr.ctx.on.action("sync-indexers"), prowlarr.state())
