# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Prowlarr answers on the URL the ingress gives it."""

import os

import jubilant

from tests.integration.helpers import PROWLARR, get, relation_data, settle


def test_prowlarr_answers_through_traefik(juju: jubilant.Juju) -> None:
    juju.deploy(
        "traefik-k8s",
        app="traefik",
        channel=os.environ.get("CHARMARR_TRAEFIK_CHANNEL", "latest/stable"),
        trust=True,
    )
    juju.integrate(f"{PROWLARR}:ingress", "traefik:ingress")
    settle(juju)

    url = relation_data(juju, f"{PROWLARR}/0", "ingress", "ingress")["url"].rstrip("/")
    code, body = get(juju, f"{url}/api/v1/system/status")
    assert code == 200, body
