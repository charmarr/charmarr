# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import yaml
from arrna.juju import manifest_problems
from conftest import CHARM

from charm import ACTIONS, RECIPE


def test_recipe_and_charmcraft_yaml_agree() -> None:
    manifest = yaml.safe_load((CHARM / "charmcraft.yaml").read_text())

    assert manifest_problems(RECIPE, manifest, actions=ACTIONS) == []
