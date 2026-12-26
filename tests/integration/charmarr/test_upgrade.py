# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The released stack refreshes to the packed charms, keeps its keys, and comes up wired."""

import os
from collections.abc import Callable
from pathlib import Path

import jubilant
import pytest

from tests.integration.charmarr.helpers import (
    CHARMS,
    WIRING,
    deploy_stack,
    keys,
    pack,
    resources,
    settle,
    started,
)


@pytest.fixture(scope="module")
def before(juju: jubilant.Juju, packs: Path) -> dict[str, str | None]:
    """The keys of the released stack, read just before every app is refreshed to its pack.

    The released stack need not reach active: refreshing is how a stuck user gets out.
    """
    deploy_stack(juju, channel=os.environ.get("CHARMARR_UPGRADE_FROM", "latest/edge"))
    started(juju)
    status = juju.status()
    stuck = {a: s.app_status.message for a, s in status.apps.items() if not s.is_active}
    print(f"\nThe released stack settled with these apps not active: {stuck}", flush=True)
    found = keys(juju)
    print(f"No key yet before the refresh: {sorted(a for a, k in found.items() if not k)}")
    for app, charm in CHARMS.items():
        options = [f"--resource={name}={image}" for name, image in resources(charm).items()]
        # A unit stuck in a failed hook takes the new charm only with --force-units.
        juju.cli("refresh", app, f"--path={pack(packs, charm)}", *options, "--force-units")
    # Units of the released charms may still sit in their failed hooks until the refresh reaches
    # them, so only active and idle at the end counts.
    settle(juju, errors_fail=False)
    return found


def test_every_app_is_active(juju: jubilant.Juju, before: dict[str, str | None]) -> None:
    status = juju.status()
    assert jubilant.all_active(status), {a: s.app_status for a, s in status.apps.items()}


def test_the_keys_are_unchanged(juju: jubilant.Juju, before: dict[str, str | None]) -> None:
    after = keys(juju)
    changed = sorted(app for app, key in before.items() if key and after[app] != key)
    assert not changed, f"the refresh changed the keys of {changed}"


@pytest.mark.parametrize("check", WIRING, ids=lambda c: c.__name__.removeprefix("check_"))
def test_the_wiring_works(
    juju: jubilant.Juju, before: dict[str, str | None], check: Callable[[jubilant.Juju], None]
) -> None:
    check(juju)
