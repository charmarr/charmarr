# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""qBittorrent starts, and its WebUI accepts the charm's credentials and no others."""

import jubilant

from tests.integration.helpers import QBITTORRENT, credentials, get, login


def test_qbittorrent_is_active_with_storage(juju: jubilant.Juju) -> None:
    app = juju.status().apps[QBITTORRENT]
    assert app.is_active, (app.app_status.current, app.app_status.message)


def test_the_webui_accepts_the_credentials(juju: jubilant.Juju) -> None:
    secret = credentials(juju)

    answer = login(juju, secret["username"], secret["password"])

    # 200 "Ok." up to qBittorrent 5.1 and an empty 204 from 5.2, with a session cookie either way.
    assert answer.startswith(("HTTP/1.1 200", "HTTP/1.1 204")), answer
    assert "Fails." not in answer, answer
    assert "SID" in answer, answer


def test_the_webui_refuses_other_credentials(juju: jubilant.Juju) -> None:
    answer = login(juju, credentials(juju)["username"], "not the password")

    assert "SID" not in answer, answer


def test_preferences_follow_the_trash_guides(juju: jubilant.Juju) -> None:
    preferences = get(juju, "/app/preferences")

    assert preferences["save_path"] == "/data/torrents"
    assert preferences["auto_tmm_enabled"] is True
