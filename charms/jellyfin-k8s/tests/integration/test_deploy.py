# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Jellyfin runs its own startup wizard and makes the API key, with no step by a person."""

import json

import jubilant

from tests.integration.helpers import JELLYFIN, URL, get, secret


def test_jellyfin_is_active_with_storage(juju: jubilant.Juju) -> None:
    app = juju.status().apps[JELLYFIN]
    assert app.is_active, (app.app_status.current, app.app_status.message)


def test_the_public_info_answers(juju: jubilant.Juju) -> None:
    code, body = get(juju, f"{URL}/System/Info/Public")

    assert code == 200, body
    assert "Version" in json.loads(body)


def test_the_charm_completed_the_wizard(juju: jubilant.Juju) -> None:
    _, body = get(juju, f"{URL}/System/Info/Public")

    assert json.loads(body)["StartupWizardCompleted"] is True


def test_the_charm_keeps_the_admin_login_and_the_key(juju: jubilant.Juju) -> None:
    assert secret(juju, "admin-credentials")["username"] == "charmarr"
    assert secret(juju, "api-key")["api-key"]


def test_the_api_key_works(juju: jubilant.Juju) -> None:
    key = secret(juju, "api-key")["api-key"]

    code, body = get(
        juju, f"{URL}/Library/VirtualFolders", f'Authorization: MediaBrowser Token="{key}"'
    )

    assert code == 200, body
