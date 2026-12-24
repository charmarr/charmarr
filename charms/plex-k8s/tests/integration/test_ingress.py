# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Plex answers at the root of the URL the ingress gives it."""

import os

import jubilant

from tests.integration.helpers import PLEX, get, relation_data, settle


def test_plex_answers_through_traefik(juju: jubilant.Juju) -> None:
    juju.deploy(
        "traefik-k8s",
        app="traefik",
        channel=os.environ.get("CHARMARR_TRAEFIK_CHANNEL", "latest/stable"),
        trust=True,
    )
    juju.integrate(f"{PLEX}:ingress", "traefik:ingress")
    settle(juju)

    url = relation_data(juju, f"{PLEX}/0", "ingress", "ingress")["url"].rstrip("/")
    code, body = get(juju, f"{url}/identity")
    assert code == 200, body
