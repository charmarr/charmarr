# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""A related download client is registered in Radarr."""

import os

import jubilant

from tests.integration.helpers import API, RADARR, STORAGE, get, settle


def test_a_related_sabnzbd_is_registered(juju: jubilant.Juju) -> None:
    juju.deploy(
        "sabnzbd-k8s",
        app="sabnzbd",
        channel=os.environ.get("CHARMARR_SABNZBD_CHANNEL", "latest/edge"),
        trust=True,
        config={"unsafe-mode": "true"},
    )
    juju.integrate("sabnzbd:media-storage", f"{STORAGE}:media-storage")
    juju.integrate(f"{RADARR}:download-client", "sabnzbd:download-client")
    settle(juju)

    code, clients = get(juju, f"{API}/downloadclient")
    assert code == 200, clients
    assert [c for c in clients if c["implementation"] == "Sabnzbd"], clients
