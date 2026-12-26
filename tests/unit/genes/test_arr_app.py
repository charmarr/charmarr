# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from arrna.contract import Identity
from genes import ingress
from genes.arr_app.handlers import edit_config
from genes.ingress.decide import url_base
from genes.ingress.facts import IngressUrl
from radarr_like import Radarr

ME = Identity(
    app="radarr", model="m", unit="radarr/0", leader=True, planned_units=1, service_host="h"
)


def test_first_runs_mount_storage_then_configure_and_start(radarr: Radarr) -> None:
    report = radarr.run()

    assert report.pod_outdated
    pod = radarr.fakes.kube.objects["StatefulSet", "radarr"]["spec"]["template"]["spec"]
    assert {"name": "charmarr-shared-data", "persistentVolumeClaim": {"claimName": "shared"}} in [
        {k: v for k, v in volume.items() if not k.startswith("$")} for volume in pod["volumes"]
    ]
    assert pod["securityContext"] == {"fsGroup": 1002}

    report = radarr.settle()

    key = radarr.fakes.secrets.stored["api-key"]["api-key"]
    assert radarr.arr.setting("ApiKey") == key
    assert radarr.arr.setting("UrlBase") == "/radarr"
    assert radarr.arr.setting("LogLevel") == "info"
    assert radarr.fakes.files.owners["radarr", "/config/config.xml"] == (1001, 1002)
    assert radarr.fakes.services.running("radarr", "radarr")
    assert ":1001:1002:" in radarr.file("/etc/passwd")
    assert report.blocked == report.waiting == ()


def test_nothing_is_written_when_nothing_changed(radarr: Radarr) -> None:
    radarr.settle()
    writes = radarr.fakes.writes

    radarr.run()

    assert radarr.fakes.writes == writes


def test_rotation_restarts_the_app_with_the_new_key(radarr: Radarr) -> None:
    radarr.settle()
    old = radarr.arr.setting("ApiKey")
    restarts = len(radarr.fakes.services.restarts)

    radarr.run(rotate=["api-key"])

    assert radarr.arr.setting("ApiKey") not in (None, old)
    assert radarr.fakes.services.restarts[restarts:].count("radarr") == 1


def test_waits_for_the_app_to_answer(radarr: Radarr) -> None:
    radarr.arr.status = 503

    report = radarr.settle()

    assert "Waiting for workload" in report.waiting
    assert radarr.arr.folders == []


def test_without_storage_nothing_runs() -> None:
    radarr = Radarr()
    radarr.unrelate("media-storage", "storage")

    report = radarr.run()

    assert report.blocked == ("Waiting for media-storage relation",)
    assert not any(plan["services"] for plan in radarr.fakes.services.plans.values())


def _shared(radarr: Radarr) -> tuple[list[str], list[str], object]:
    pod = radarr.fakes.kube.objects["StatefulSet", "radarr"]["spec"]["template"]["spec"]
    volumes = [v["name"] for v in pod.get("volumes") or []]
    (container,) = [c for c in pod["containers"] if c["name"] == "radarr"]
    mounts = [m["mountPath"] for m in container.get("volumeMounts") or []]
    return volumes, mounts, pod.get("securityContext")


def test_without_the_relation_the_storage_leaves_the_pod(radarr: Radarr) -> None:
    radarr.settle()
    radarr.unrelate("media-storage", "storage")

    report = radarr.settle()

    volumes, mounts, context = _shared(radarr)
    assert "charmarr-shared-data" not in volumes
    assert "/data" not in mounts
    assert context is None
    assert report.blocked == ("Waiting for media-storage relation",)


def test_a_new_mount_path_replaces_the_old_one(radarr: Radarr) -> None:
    radarr.settle()
    radarr.relate("media-storage", "storage", {"pvc_name": "shared", "mount_path": "/media"})

    radarr.settle()

    _, mounts, _ = _shared(radarr)
    assert "/media" in mounts and "/data" not in mounts


def test_other_units_only_tell_kubernetes_when_the_app_is_ready() -> None:
    radarr = Radarr(leader=False)

    radarr.settle()

    plan = radarr.fakes.services.plans["radarr"]
    assert plan["checks"]["radarr-ready"]["http"] == {"url": "http://localhost:7878/radarr/ping"}
    assert not plan["services"]
    assert radarr.fakes.secrets.stored == {}


def test_url_base_comes_from_the_ingress() -> None:
    assert url_base(IngressUrl(url="http://10.0.0.1/media-radarr/"), ME).path == "/media-radarr"
    assert url_base(IngressUrl(url="https://radarr.example.com"), ME).path is None
    assert url_base(IngressUrl(), ME).path == "/radarr"


def test_config_edits_keep_everything_else() -> None:
    config = "<Config>\n  <LogLevel>debug</LogLevel>\n  <UrlBase>/old</UrlBase>\n</Config>\n"

    edited = edit_config(config, {"UrlBase": None, "ApiKey": "k", "LogLevel": "info"})

    assert edited == "<Config>\n  <LogLevel>info</LogLevel>\n  <ApiKey>k</ApiKey>\n</Config>\n"


def test_storage_with_unreadable_data_waits() -> None:
    radarr = Radarr()
    radarr.relate("media-storage", "storage", {"puid": 1})

    report = radarr.run()

    assert "Waiting for media-storage data" in report.waiting


def test_ingress_url_is_read_from_the_library() -> None:
    class Library:
        url = "http://x/y"

    assert ingress.read(Library()) == IngressUrl(url="http://x/y")
