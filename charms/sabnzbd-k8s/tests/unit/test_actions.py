# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""What SABnzbd, the cluster and Juju look like after an action."""

import pytest
from conftest import Sabnzbd, api_key, storage
from ops import testing


def started(sabnzbd: Sabnzbd) -> testing.State:
    return sabnzbd.reconcile(sabnzbd.state(storage(), config={"unsafe-mode": True}))


def test_rotate_api_key(sabnzbd: Sabnzbd) -> None:
    state = started(sabnzbd)
    old = api_key(state)

    state = sabnzbd.run(sabnzbd.ctx.on.action("rotate-api-key"), state)

    assert api_key(state) != old
    assert sabnzbd.setting("api_key") == api_key(state)
    assert sabnzbd.ctx.action_results == {"result": "Done"}


def test_the_running_service_is_stopped_before_the_key_in_the_ini_changes(
    sabnzbd: Sabnzbd,
) -> None:
    state = started(sabnzbd)
    assert not [c for c in sabnzbd.commands("sabnzbd") if c[0] == "env"]

    sabnzbd.run(sabnzbd.ctx.on.action("rotate-api-key"), state)

    stop = ["env", "PEBBLE_SOCKET=/charm/container/pebble.socket", "/charm/bin/pebble"]
    assert [*stop, "stop", "sabnzbd"] in sabnzbd.commands("sabnzbd")


def test_rotated_key_restarts_sabnzbd_and_the_exporter(sabnzbd: Sabnzbd) -> None:
    state = started(sabnzbd)
    before = state.get_container("sabnzbd").plan.services["sabnzbd"].environment

    state = sabnzbd.run(sabnzbd.ctx.on.action("rotate-api-key"), state)
    state = sabnzbd.reconcile(state)

    assert state.get_container("sabnzbd").plan.services["sabnzbd"].environment != before
    exporter = state.get_container("sabnzbd-exporter").plan.services["sabnzbd-exporter"]
    assert exporter.environment["SABNZBD_APIKEYS"] == api_key(state)


def test_rotate_api_key_needs_the_leader(sabnzbd: Sabnzbd) -> None:
    with pytest.raises(testing.ActionFailed, match="only run on the leader"):
        sabnzbd.run(sabnzbd.ctx.on.action("rotate-api-key"), sabnzbd.state(leader=False))
