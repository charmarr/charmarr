# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Recyclarr writes the chosen quality profiles into Sonarr."""

import jubilant

from tests.integration.helpers import API, SONARR, get, settle


def test_the_sync_action_writes_quality_profiles(juju: jubilant.Juju) -> None:
    juju.config(SONARR, {"trash-profiles": "web-1080p"})
    settle(juju)
    juju.run(f"{SONARR}/0", "sync-trash-profiles")

    code, profiles = get(juju, f"{API}/qualityprofile")
    assert code == 200, profiles
    assert profiles, "no quality profiles"
