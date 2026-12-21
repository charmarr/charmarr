# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from pathlib import Path

import pytest

from toy_harness import Toy


@pytest.fixture
def toy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Toy:
    return Toy(tmp_path, monkeypatch)
