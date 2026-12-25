# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from genes.ingress.facts import IngressUrl
from genes.root_folder.facts import LibrarySettings
from radarr_like import Radarr

SEERR = {"requester": "seerr", "instance_name": "seerr"}


def test_root_folder_is_created_and_only_added(radarr: Radarr) -> None:
    radarr.arr.folders.append({"id": 99, "path": "/data/old"})

    radarr.settle()
    radarr.run()

    assert [f["path"] for f in radarr.arr.folders] == ["/data/old", "/data/media/movies"]
    assert radarr.fakes.files.owners["radarr", "/data/media/movies"] == (1001, 1002)


def test_request_managers_learn_profiles_folder_and_variant(radarr: Radarr) -> None:
    radarr.app.settings[LibrarySettings] = LibrarySettings(variant="4k")
    radarr.relate("media-manager", "seerr", SEERR)

    radarr.settle()

    assert radarr.fakes.relations.published["media-manager"] == {
        "api_url": "http://radarr.media.svc.cluster.local:7878",
        "api_key_secret_id": "secret:api-key",
        "manager": "radarr",
        "instance_name": "radarr",
        "base_path": "/radarr",
        "quality_profiles": [{"id": 1, "name": "Any"}],
        "root_folders": ["/data/movies-uhd"],
        "variant": "4k",
    }


def test_profiles_are_not_read_without_a_request_manager(radarr: Radarr) -> None:
    radarr.settle()

    assert not any(url.endswith("/qualityprofile") for _, url in radarr.fakes.http.calls)


def test_prowlarr_learns_where_the_app_is(radarr: Radarr) -> None:
    radarr.settle()

    assert radarr.fakes.relations.published["media-indexer"] == {
        "api_url": "http://radarr.media.svc.cluster.local:7878",
        "api_key_secret_id": "secret:api-key",
        "manager": "radarr",
        "instance_name": "radarr",
        "base_path": "/radarr",
    }
    assert ("media-indexer", "api-key") in radarr.fakes.relations.shared


def test_exporter_gets_the_key_and_queue_becomes_metrics(radarr: Radarr) -> None:
    radarr.arr.queue = [
        {"title": "Film", "status": "downloading", "protocol": "torrent", "size": 9, "sizeleft": 4}
    ]

    radarr.settle()

    service = radarr.fakes.services.plans["scraparr"]["services"]["scraparr"]
    assert service["environment"]["RADARR_API_KEY"] == radarr.arr.setting("ApiKey")
    metrics = radarr.fakes.process.files["metrics.prom"]
    labels = '{title="Film",status="downloading",protocol="torrent"}'
    assert f"charmarr_queue_item_size_bytes{labels} 9.0" in metrics
    assert f"charmarr_queue_item_remaining_bytes{labels} 4.0" in metrics


def test_only_the_app_decides_readiness_never_scraparr(radarr: Radarr) -> None:
    radarr.settle()

    plans = radarr.fakes.services.plans
    assert "radarr-ready" in plans["radarr"]["checks"]
    assert plans["scraparr"]["services"]
    assert not plans["scraparr"]["checks"]


def test_relation_metrics_and_crowsnest(radarr: Radarr) -> None:
    radarr.relate("media-manager", "seerr", SEERR)

    radarr.settle()

    metrics = radarr.fakes.process.files["metrics.prom"]
    assert (
        'charmarr_relation_bound{relation="media-storage",role="requires",required="true"} 1'
        in metrics
    )
    assert (
        'charmarr_relation_edge{relation="media-manager",from_app="seerr",to_app="radarr"} 1'
        in metrics
    )
    assert (
        'charmarr_relation_edge{relation="media-storage",from_app="radarr",to_app="storage"} 1'
        in metrics
    )
    assert radarr.fakes.relations.published["crowsnest"] == {
        "topology_url": "http://radarr.media.svc.cluster.local:9099/metrics",
        "app_name": "radarr",
        "model_name": "media",
    }
    assert radarr.fakes.unit.open == {7878, 9099}


def test_an_ingress_that_comes_later_moves_the_url_base(radarr: Radarr) -> None:
    """Until it restarts, the app still serves under the old base and redirects the new one."""
    radarr.relate("media-manager", "seerr", SEERR)
    radarr.settle()

    radarr.ingress = IngressUrl(url="http://10.0.0.1/media-radarr")
    radarr.settle()

    assert radarr.arr.setting("UrlBase") == "/media-radarr"
    assert radarr.fakes.relations.published["media-manager"]["quality_profiles"]
