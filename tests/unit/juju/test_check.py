# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import copy

from _toy import RECIPE
from arrna import Gene, Offer
from arrna.juju import manifest_problems, removed_endpoints
from toy_harness import MANIFEST


def test_options_read_by_a_library_count_as_used() -> None:
    offer = Offer(endpoint="backend", create=lambda charm: None, options=("greeting", "extra"))
    genes = [*RECIPE, Gene(name="library", offers=(offer,))]
    manifest = copy.deepcopy(MANIFEST)
    del manifest["requires"]["backend"]
    manifest["requires"]["backend"] = {"interface": "x"}

    assert manifest_problems(genes, manifest, actions=["ping"]) == [
        "config option extra is not in the manifest"
    ]


def test_toy_matches_its_manifest() -> None:
    assert manifest_problems(RECIPE, MANIFEST, actions=["ping"]) == []


def test_each_side_missing_something_is_reported() -> None:
    manifest = copy.deepcopy(MANIFEST)
    del manifest["requires"]["backend"]
    del manifest["config"]["options"]["greeting"]
    manifest["containers"]["extra"] = {}
    manifest["storage"]["cache"] = {}

    assert manifest_problems(RECIPE, manifest) == [
        "endpoint backend is not in the manifest",
        "container extra is not used by a gene",
        "storage cache is not used by a gene",
        "config option greeting is not in the manifest",
        "action ping is not used by a gene",
    ]


def test_removed_renamed_or_changed_endpoints_need_permission() -> None:
    manifest = copy.deepcopy(MANIFEST)
    manifest["provides"]["renamed"] = manifest["provides"].pop("server")
    manifest["requires"]["backend"]["interface"] = "other"

    assert removed_endpoints(MANIFEST, manifest) == ["backend", "server"]
    assert removed_endpoints(MANIFEST, manifest, allowed=["server", "backend"]) == []
    assert removed_endpoints(MANIFEST, MANIFEST) == []
