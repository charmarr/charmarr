# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import pytest
from sabnzbd_like import INI, Sabnzbd

from genes.ingress.facts import IngressUrl
from genes.sabnzbd import ini
from genes.sabnzbd.facts import SabSettings
from genes.vpn_client.decide import UNPROTECTED

GATEWAY = {
    "gateway_dns_name": "gluetun.media.svc.cluster.local",
    "cluster_cidrs": "10.1.0.0/16,10.152.183.0/24",
    "cluster_dns_ip": "10.152.183.10",
    "vpn_connected": True,
    "instance_name": "gluetun",
}
USER_INI = """\
__version__ = 19
[misc]
api_key = old
bandwidth_max = 50M
host_whitelist = "somewhere,"
[servers]
[[news.example.org]]
host = news.example.org
password = hunter2
"""


@pytest.fixture
def sab() -> Sabnzbd:
    return Sabnzbd(unsafe_mode=True)


def test_first_run_writes_the_ini_and_starts_sabnzbd(sab: Sabnzbd) -> None:
    report = sab.settle()

    key = sab.fakes.secrets.stored["api-key"]["api-key"]
    assert sab.misc() == {
        "api_key": (key,),
        "host": ("0.0.0.0",),
        "port": ("8080",),
        "host_whitelist": ("sabnzbd", "localhost"),
        "url_base": ("/sabnzbd",),
    }
    assert sab.fakes.services.running("sabnzbd", "sabnzbd")
    assert sab.fakes.files.owners["sabnzbd", INI] == (1000, 1000)
    assert report.blocked == report.waiting == ()


def test_sabnzbd_ini_keeps_what_the_user_set(sab: Sabnzbd) -> None:
    sab.fakes.files.write("sabnzbd", INI, USER_INI, uid=0, gid=0, mode=0o644)

    sab.settle()

    assert "bandwidth_max = 50M" in sab.ini()
    assert (
        "[servers]\n[[news.example.org]]\nhost = news.example.org\npassword = hunter2" in sab.ini()
    )
    assert sab.misc()["api_key"] == (sab.fakes.secrets.stored["api-key"]["api-key"],)
    assert sab.misc()["host_whitelist"] == ("sabnzbd", "localhost")


def test_a_changed_ini_stops_the_running_service_before_it_is_written(sab: Sabnzbd) -> None:
    sab.settle()
    sab.fakes.exec.calls.clear()

    sab.run(rotate=["api-key"])

    stop = ("env", "PEBBLE_SOCKET=/charm/container/pebble.socket", "/charm/bin/pebble")
    assert (*stop, "stop", "sabnzbd") in sab.fakes.exec.calls
    assert sab.misc()["api_key"] == (sab.fakes.secrets.stored["api-key"]["api-key"],)


def test_nothing_is_written_when_nothing_changed(sab: Sabnzbd) -> None:
    sab.settle()
    writes = sab.fakes.writes

    sab.run()

    assert sab.fakes.writes == writes


def test_an_ini_that_sabnzbd_reformatted_is_not_rewritten(sab: Sabnzbd) -> None:
    sab.settle()
    key = sab.fakes.secrets.stored["api-key"]["api-key"]
    reformatted = (
        f"[misc]\n  api_key = {key}\n  host = 0.0.0.0\n  port = 8080\n"
        '  url_base = "/sabnzbd"\n  host_whitelist = sabnzbd, localhost,\n'
    )
    sab.fakes.files.write("sabnzbd", INI, reformatted, uid=1000, gid=1000, mode=0o644)
    writes = sab.fakes.writes

    sab.run()

    assert sab.ini() == reformatted
    assert sab.fakes.writes == writes


@pytest.mark.parametrize(
    ("extra", "expected"),
    [
        ("", ("sabnzbd", "localhost")),
        ("a.org, b.org", ("sabnzbd", "localhost", "a.org", "b.org")),
        ("*", ("*",)),
        ("a.org\nlog_level = 2", ("sabnzbd", "localhost", "a.org", "log_level", "=", "2")),
    ],
)
def test_host_whitelist(extra: str, expected: tuple[str, ...]) -> None:
    sab = Sabnzbd(unsafe_mode=True)
    sab.app.settings[SabSettings] = SabSettings(host_whitelist=extra)

    sab.settle()

    assert sab.misc()["host_whitelist"] == expected


def test_url_base_follows_the_ingress(sab: Sabnzbd) -> None:
    sab.ingress = IngressUrl(url="http://10.0.0.1/media-sabnzbd")
    sab.settle()
    assert sab.misc()["url_base"] == ("/media-sabnzbd",)
    assert sab.fakes.relations.published["download-client"]["base_path"] == "/media-sabnzbd"

    sab.ingress = IngressUrl(url="http://sab.example.org/")
    sab.settle()
    assert "url_base" not in sab.misc()


def test_download_folders_and_a_category_for_each_media_manager(sab: Sabnzbd) -> None:
    sab.relate("download-client", "radarr", {"manager": "radarr", "instance_name": "radarr-4k"})
    sab.relate("download-client", "other", {"manager": "mystery", "instance_name": "other"})

    sab.settle()

    assert sab.api.misc == {
        "complete_dir": "/data/usenet/complete",
        "download_dir": "/data/usenet/incomplete",
    }
    assert sab.api.categories == {"radarr-4k": "movies", "other": "other"}


def test_categories_are_only_written_when_they_differ(sab: Sabnzbd) -> None:
    sab.relate("download-client", "sonarr", {"manager": "sonarr", "instance_name": "sonarr"})
    sab.settle()
    writes = len(sab.api.writes)

    sab.run()
    assert len(sab.api.writes) == writes

    sab.api.categories["sonarr"] = "elsewhere"
    sab.run()
    assert sab.api.categories["sonarr"] == "tv"


def test_the_api_key_is_offered_to_the_media_managers(sab: Sabnzbd) -> None:
    sab.relate("download-client", "radarr", {"manager": "radarr", "instance_name": "radarr"})

    sab.settle()

    assert sab.fakes.relations.published["download-client"] == {
        "api_url": "http://sabnzbd.media.svc.cluster.local:8080",
        "api_key_secret_id": "secret:api-key",
        "credentials_secret_id": None,
        "client": "sabnzbd",
        "client_type": "usenet",
        "instance_name": "sabnzbd",
        "base_path": "/sabnzbd",
    }
    assert ("download-client", "api-key") in sab.fakes.relations.shared


def test_waits_for_sabnzbd_to_answer(sab: Sabnzbd) -> None:
    sab.settle()
    sab.api.down = True

    report = sab.run()

    assert report.waiting == ("Waiting for workload",)


def test_a_key_sabnzbd_does_not_accept_is_not_an_answer(sab: Sabnzbd) -> None:
    sab.settle()
    sab.api.accepts = "another-key"

    report = sab.run()

    assert report.waiting == ("Waiting for workload",)


def test_the_exporter_reads_sabnzbd_under_its_url_base(sab: Sabnzbd) -> None:
    sab.settle()

    plan = sab.fakes.services.plan("sabnzbd-exporter")["services"]["sabnzbd-exporter"]
    assert plan["environment"] == {
        "SABNZBD_BASEURLS": "http://localhost:8080/sabnzbd",
        "SABNZBD_APIKEYS": sab.fakes.secrets.stored["api-key"]["api-key"],
        "METRICS_PORT": "9387",
    }


def test_only_sabnzbd_decides_readiness_never_its_exporter(sab: Sabnzbd) -> None:
    sab.settle()

    plans = sab.fakes.services.plans
    assert "sabnzbd-ready" in plans["sabnzbd"]["checks"]
    assert plans["sabnzbd-exporter"]["services"]
    assert not plans["sabnzbd-exporter"]["checks"]


def test_queue_gauges_and_the_unsafe_mode_gauge() -> None:
    sab = Sabnzbd(unsafe_mode=True)
    sab.api.slots = [
        {"filename": "A", "status": "Downloading", "cat": "tv", "mb": "2", "mbleft": "1.5"},
        {"filename": "B", "status": "Queued", "cat": "movies", "mb": "?", "mbleft": "0"},
    ]

    sab.settle()

    served = sab.fakes.process.files["metrics.prom"]
    assert "charmarr_unsafe_mode_enabled 1.0" in served
    assert (
        'charmarr_queue_item_size_bytes{title="A",status="Downloading",category="tv"} 2097152.0'
        in served
    )
    assert (
        'charmarr_queue_item_remaining_bytes{title="A",status="Downloading",category="tv"} 1572864.0'
        in served
    )
    assert 'title="B",status="Queued",category="movies"} 0.0' in served


def test_a_queue_that_cannot_be_read_gives_no_gauges(sab: Sabnzbd) -> None:
    sab.settle()
    sab.api.slots = [{"filename": "A", "mb": "1", "mbleft": "1"}]
    sab.settle()
    assert "charmarr_queue_item" in sab.fakes.process.files["metrics.prom"]

    sab.api.slots = []
    sab.run()

    assert "charmarr_queue_item" not in sab.fakes.process.files["metrics.prom"]


def test_only_the_leader_runs_sabnzbd_but_every_unit_checks_readiness() -> None:
    sab = Sabnzbd(unsafe_mode=True)
    sab.app.identity = sab.app.identity.model_copy(update={"leader": False})

    sab.run()

    assert not sab.fakes.services.running("sabnzbd", "sabnzbd")
    assert "sabnzbd-ready" in sab.fakes.services.plan("sabnzbd")["checks"]


# --- the VPN


def test_without_a_gateway_nothing_runs_and_it_says_why() -> None:
    sab = Sabnzbd()

    report = sab.run()

    assert report.blocked == (UNPROTECTED,)
    assert not sab.fakes.services.running("sabnzbd", "sabnzbd")
    assert sab.ini() == ""
    assert "download-client" not in sab.fakes.relations.published


def test_behind_a_gateway_sabnzbd_runs_with_the_kill_switch() -> None:
    sab = Sabnzbd()
    sab.relate("vpn-gateway", "gluetun", GATEWAY)

    report = sab.settle()

    assert report.blocked == ()
    assert sab.fakes.services.running("sabnzbd", "sabnzbd")
    assert (
        "killswitch.sh"
        in sab.fakes.kube.objects["ConfigMap", "sabnzbd-gateway-client-config"]["data"]
    )


def test_a_removed_gateway_blocks_sabnzbd_but_keeps_the_kill_switch() -> None:
    sab = Sabnzbd()
    sab.relate("vpn-gateway", "gluetun", GATEWAY)
    sab.settle()
    init = sab.fakes.kube.objects["StatefulSet", "sabnzbd"]["spec"]["template"]["spec"][
        "initContainers"
    ]

    sab.unrelate("vpn-gateway", "gluetun")
    report = sab.settle()

    assert report.blocked == (UNPROTECTED,)
    config = sab.fakes.kube.objects["ConfigMap", "sabnzbd-gateway-client-config"]
    assert "killswitch.sh" in config["data"]
    assert (
        sab.fakes.kube.objects["StatefulSet", "sabnzbd"]["spec"]["template"]["spec"][
            "initContainers"
        ]
        == init
    )


def test_unsafe_mode_runs_without_a_gateway() -> None:
    sab = Sabnzbd(unsafe_mode=True)

    report = sab.settle()

    assert report.blocked == ()
    assert sab.fakes.services.running("sabnzbd", "sabnzbd")
    assert ("ConfigMap", "sabnzbd-gateway-client-config") not in sab.fakes.kube.objects


# --- ini editing


def test_edit_adds_the_section_to_a_file_without_one() -> None:
    assert ini.edit("[servers]\n", {"port": "8080"}) == "[servers]\n\n[misc]\nport = 8080\n"


def test_edit_removes_a_key_and_ignores_one_that_is_missing() -> None:
    text = "[misc]\nurl_base = /a\nport = 1\n[other]\nurl_base = /keep\n"

    assert (
        ini.edit(text, {"url_base": None, "gone": None})
        == "[misc]\nport = 1\n[other]\nurl_base = /keep\n"
    )


def test_edit_adds_keys_before_the_blank_lines_that_end_the_section() -> None:
    assert ini.edit("[misc]\na = 1\n\n[x]\n", {"b": "2"}) == "[misc]\na = 1\nb = 2\n\n[x]\n"


def test_an_ini_value_on_two_lines_is_refused() -> None:
    with pytest.raises(ValueError, match="one line"):
        ini.edit("[misc]\n", {"host_whitelist": "a\nb = c"})
