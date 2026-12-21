# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import pytest

from radarr_like import Radarr


@pytest.fixture
def radarr() -> Radarr:
    radarr = Radarr()
    radarr.fakes.files.make_dir("radarr", "/config", uid=0, gid=0)
    return radarr
