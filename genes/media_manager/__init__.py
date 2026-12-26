# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Tells request managers such as Seerr how to reach the app and what it offers."""

from arrna import Desired, Endpoints, Gene, Identity
from arrna.effects import Publish
from arrna.ports import Http
from genes.arr_app.facts import ArrApi
from genes.ingress.facts import UrlBase
from genes.media_manager.facts import MediaManagerData, QualityProfile, QualityProfiles
from genes.root_folder.facts import Library

ENDPOINT = "media-manager"


def gene(*, manager: str, port: int, api_key: str) -> Gene:
    """`api_key` is the label of the credential that holds the app's key."""

    def offer(me: Identity, profiles: QualityProfiles, library: Library, base: UrlBase) -> Desired:
        values = {
            "api_url": f"http://{me.service_host}:{port}",
            "manager": manager,
            "instance_name": me.app,
            "base_path": base.path,
            "quality_profiles": [p.model_dump() for p in profiles.profiles],
            "root_folders": [library.path],
            "variant": library.variant,
        }
        publish = Publish(
            endpoint=ENDPOINT,
            model=MediaManagerData,
            values=values,
            secrets={"api_key_secret_id": api_key},
        )
        return Desired.of(publish)

    return Gene(
        name="media_manager", observe=quality_profiles, decide=offer, endpoints=(ENDPOINT,)
    )


def quality_profiles(api: ArrApi, endpoints: Endpoints, http: Http) -> QualityProfiles:
    if not endpoints.related.get(ENDPOINT):
        return QualityProfiles()
    found = api.call(http, "GET", "/qualityprofile")
    return QualityProfiles(
        profiles=tuple(QualityProfile(id=p["id"], name=p["name"]) for p in found)
    )
