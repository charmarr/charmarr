# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""One model per test module, from pytest-jubilant. On a failure, what the model looked like."""

import os
from collections.abc import Generator
from pathlib import Path

import jubilant
import pytest

from tests.integration.charmarr.helpers import dump

MODEL = pytest.StashKey[jubilant.Juju]()


@pytest.fixture(scope="module")
def juju(juju: jubilant.Juju, request: pytest.FixtureRequest) -> jubilant.Juju:
    """pytest-jubilant hides add-model's errors, so the model may be missing. Make it, or fail."""
    try:
        juju.cli("show-model", juju.model or "", include_model=False)
    except jubilant.CLIError:
        juju.add_model(juju.model or "")
    request.config.stash[MODEL] = juju
    return juju


@pytest.fixture(scope="session")
def packs() -> Path:
    found = os.environ.get("CHARMS_DIR")
    assert found, "CHARMS_DIR names no directory of packed charms"
    return Path(found)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item,
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    report = yield
    juju = item.config.stash.get(MODEL, None)
    if report.failed and juju:
        try:
            found = dump(juju)
        except jubilant.CLIError as e:
            found = f"could not read the model: {e}"
        report.sections.append(("juju status and debug-log", found))
    return report
