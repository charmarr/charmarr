# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""A related Radarr is an application in Prowlarr, and the apps agree on the keys."""

import jubilant

from tests.integration.helpers import (
    API,
    PROWLARR,
    RADARR_DIR,
    STORAGE,
    deploy_storage,
    get,
    radarr,
    resources,
    settle,
)

RADARR = "radarr"


def test_a_related_radarr_is_registered_as_an_application(juju: jubilant.Juju) -> None:
    deploy_storage(juju)
    # The Radarr built from this checkout, so that both sides of the relation are the new ones.
    juju.deploy(str(radarr()), app=RADARR, trust=True, resources=resources(RADARR_DIR))
    juju.integrate(f"{RADARR}:media-storage", f"{STORAGE}:media-storage")
    juju.integrate(f"{RADARR}:media-indexer", f"{PROWLARR}:media-indexer")
    settle(juju)

    code, applications = get(juju, f"{API}/applications")
    assert code == 200, applications
    assert [a for a in applications if a["name"] == RADARR], applications


def test_prowlarr_pushed_its_indexers_to_the_application_once_connected(
    juju: jubilant.Juju,
) -> None:
    code, commands = get(juju, f"{API}/command")
    assert code == 200, commands
    assert [c for c in commands if c["name"] == "ApplicationIndexerSync"], commands
