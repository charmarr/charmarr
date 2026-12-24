# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Recyclarr writes the chosen quality profiles into Radarr."""

import jubilant

from tests.integration.helpers import API, RADARR, get, settle


def test_the_sync_action_writes_quality_profiles(juju: jubilant.Juju) -> None:
    juju.config(RADARR, {"trash-profiles": "hd-bluray-web"})
    settle(juju)
    juju.run(f"{RADARR}/0", "sync-trash-profiles")

    code, profiles = get(juju, f"{API}/qualityprofile")
    assert code == 200, profiles
    assert profiles, "no quality profiles"
