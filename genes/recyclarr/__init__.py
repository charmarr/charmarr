# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Quality profiles from the TRaSH Guides, synced by Recyclarr once a day.

Uses the `trash-profiles` option, or the variant's default.
"""

from collections.abc import Mapping
from datetime import timedelta

from arrna import Action, Desired, Gene, Once
from genes.arr_app.facts import ArrApi
from genes.recyclarr.facts import RecyclarrSettings, RecyclarrSync
from genes.recyclarr.handlers import recyclarr_sync
from genes.root_folder.facts import Library, Variant

NAME = "recyclarr"
# The guides change upstream, so syncing only on changes here is not enough.
EVERY = timedelta(days=1)


def gene(*, container: str, defaults: Mapping[Variant, str]) -> Gene:
    def sync(settings: RecyclarrSettings, library: Library, api: ArrApi) -> Desired:
        wanted = settings.trash_profiles.strip() or defaults.get(library.variant, "")
        templates = tuple(t.strip() for t in wanted.split(",") if t.strip())
        if not templates:
            return Desired()
        effect = RecyclarrSync(
            container=container, templates=templates, url=api.url, api_key=api.key
        )
        return Desired.of(
            Once(name=NAME, effect=effect, inputs=(templates, api.url, api.key), max_age=EVERY)
        )

    return Gene(
        name="recyclarr",
        decide=sync,
        handlers={RecyclarrSync: recyclarr_sync},
        actions=(Action(name="sync-trash-profiles", reruns=NAME),),
        containers=(container,),
    )
