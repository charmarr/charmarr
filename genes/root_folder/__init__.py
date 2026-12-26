# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The root folder for the instance's variant: standard, 4k or anime."""

from collections.abc import Mapping

from arrna import Desired, Gene
from arrna.effects import EnsureDir
from arrna.ports import Http
from genes.arr_app.facts import ArrApi
from genes.root_folder.facts import Library, LibrarySettings, RootFolder, Variant
from genes.storage_client.facts import RunAs


def gene(*, container: str, folders: Mapping[Variant, str]) -> Gene:
    def library(settings: LibrarySettings) -> Library:
        return Library(variant=settings.variant, path=folders[settings.variant])

    def folder(library: Library, run: RunAs, api: ArrApi) -> Desired:
        return Desired.of(
            EnsureDir(container=container, path=library.path, uid=run.uid, gid=run.gid),
            RootFolder(api=api, path=library.path),
        )

    return Gene(
        name="root_folder",
        derive=library,
        decide=folder,
        handlers={RootFolder: root_folder},
    )


def root_folder(effect: RootFolder, http: Http) -> bool:
    folders = effect.api.call(http, "GET", "/rootfolder")
    if any(folder["path"] == effect.path for folder in folders):
        return False
    effect.api.call(http, "POST", "/rootfolder", {"path": effect.path})
    return True
