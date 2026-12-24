# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Radarr answers on the URL the ingress gives it."""

import os

import jubilant

from tests.integration.helpers import RADARR, get, relation_data, settle


def test_radarr_answers_through_traefik(juju: jubilant.Juju) -> None:
    juju.deploy(
        "traefik-k8s",
        app="traefik",
        channel=os.environ.get("CHARMARR_TRAEFIK_CHANNEL", "latest/stable"),
        trust=True,
    )
    juju.integrate(f"{RADARR}:ingress", "traefik:ingress")
    settle(juju)

    url = relation_data(juju, f"{RADARR}/0", "ingress", "ingress")["url"].rstrip("/")
    code, body = get(juju, f"{url}/api/v3/system/status")
    assert code == 200, body
