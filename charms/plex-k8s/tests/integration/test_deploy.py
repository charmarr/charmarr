# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Plex starts and waits to be claimed."""

import jubilant

from tests.integration.helpers import PLEX, get


def test_plex_answers_on_its_identity_endpoint(juju: jubilant.Juju) -> None:
    code, body = get(juju, "http://localhost:32400/identity")

    assert code == 200, body
    assert "MediaContainer" in body


def test_plex_waits_for_a_claim_token(juju: jubilant.Juju) -> None:
    unit = juju.status().apps[PLEX].units[f"{PLEX}/0"]

    assert unit.workload_status.current == "waiting"
    assert "claim-token" in unit.workload_status.message.lower()
