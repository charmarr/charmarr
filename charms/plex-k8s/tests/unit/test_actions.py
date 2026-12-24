# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""What Plex looks like after the force-reclaim action."""

import pytest
from conftest import Plex, storage
from fakes import FRESH
from ops import testing

CLAIMED = FRESH.replace("/>", ' PlexOnlineToken="online-0"/>')


def reclaim(plex: Plex, token: str, state: testing.State) -> testing.State:
    return plex.run(plex.ctx.on.action("force-reclaim", params={"claim-token": token}), state)


def test_force_reclaim_replaces_the_account(plex: Plex) -> None:
    plex.plex.start(CLAIMED)
    state = plex.state(storage())

    reclaim(plex, "claim-2", state)

    assert 'PlexOnlineToken="online-2"' in plex.plex.preferences()
    assert 'ProcessedMachineIdentifier="machine-1"' in plex.plex.preferences()


def test_the_new_account_reaches_the_exporter(plex: Plex) -> None:
    plex.plex.start(CLAIMED)
    state = plex.reconcile(plex.state(storage()))
    reclaim(plex, "claim-2", state)

    state = plex.reconcile(state)

    exporter = state.get_container("plex-exporter").plan.services["plex-exporter"]
    assert exporter.environment["PLEX_TOKEN"] == "online-2"


def test_force_reclaim_needs_a_token(plex: Plex) -> None:
    plex.plex.start(CLAIMED)

    with pytest.raises(testing.ActionFailed, match="claim-token parameter is required"):
        reclaim(plex, "  ", plex.state(storage()))


def test_a_token_plex_tv_refuses_changes_nothing(plex: Plex) -> None:
    plex.plex.start(CLAIMED)

    with pytest.raises(testing.ActionFailed, match="Failed to exchange claim token"):
        reclaim(plex, "wrong", plex.state(storage()))

    assert 'PlexOnlineToken="online-0"' in plex.plex.preferences()


def test_force_reclaim_waits_for_plex_to_make_its_identity(plex: Plex) -> None:
    with pytest.raises(testing.ActionFailed, match=r"Preferences\.xml not found"):
        reclaim(plex, "claim-1", plex.state(storage()))
    assert plex.plex_tv.exchanged == []
