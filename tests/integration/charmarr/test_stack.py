# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The whole stack, deployed fresh from the packed charms, comes up wired together."""

from pathlib import Path

import jubilant
import pytest

from tests.integration.charmarr.helpers import (
    check_download_clients,
    check_jellyfin,
    check_prowlarr,
    check_seerr,
    check_vpn,
    deploy_stack,
    settle,
)


@pytest.fixture(scope="module", autouse=True)
def stack(juju: jubilant.Juju, packs: Path) -> None:
    deploy_stack(juju, packs=packs)
    settle(juju)


def test_every_app_is_active(juju: jubilant.Juju) -> None:
    status = juju.status()
    assert jubilant.all_active(status), {a: s.app_status for a, s in status.apps.items()}


def test_radarr_and_sonarr_list_both_download_clients(juju: jubilant.Juju) -> None:
    check_download_clients(juju)


def test_prowlarr_syncs_both_arrs_and_uses_flaresolverr(juju: jubilant.Juju) -> None:
    check_prowlarr(juju)


def test_jellyfin_has_a_library_for_each_arr(juju: jubilant.Juju) -> None:
    check_jellyfin(juju)


def test_seerr_set_up_through_jellyfin_with_both_arrs(juju: jubilant.Juju) -> None:
    check_seerr(juju)


def test_qbittorrent_downloads_through_the_vpn(juju: jubilant.Juju) -> None:
    check_vpn(juju)
