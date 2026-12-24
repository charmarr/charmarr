# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""SABnzbd tells a related media manager how to reach it, and files its downloads."""

import jubilant

from tests.integration.helpers import (
    RADARR,
    ROOT,
    SABNZBD,
    STORAGE,
    get,
    other_charm,
    relation_data,
    resources,
    settle,
)


def test_a_related_media_manager_is_told_how_to_reach_sabnzbd(juju: jubilant.Juju) -> None:
    radarr = other_charm("radarr-k8s")
    juju.deploy(
        str(radarr),
        app=RADARR,
        trust=True,
        resources=resources(ROOT / "charms/radarr-k8s"),
    )
    juju.integrate(f"{RADARR}:media-storage", f"{STORAGE}:media-storage")
    juju.integrate(f"{RADARR}:download-client", f"{SABNZBD}:download-client")
    settle(juju)

    data = relation_data(juju, f"{RADARR}/0", "download-client", "config")
    assert data["api_url"] == f"http://{SABNZBD}.{juju.model}.svc.cluster.local:8080"
    assert data["api_key_secret_id"]
    assert (data["client"], data["client_type"], data["instance_name"]) == (
        "sabnzbd",
        "usenet",
        SABNZBD,
    )


def test_the_media_manager_gets_a_category(juju: jubilant.Juju) -> None:
    code, body = get(juju, "get_config")

    assert code == 200, body
    categories = {c["name"]: c["dir"] for c in body["config"]["categories"]}
    assert categories[RADARR] == "movies"
