# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import re

import pytest
from qbittorrent_like import QBittorrent

from arrna import Peer, Peers
from genes.download_clients.facts import DownloadClientRequest
from genes.download_clients.offer import categories
from genes.qbittorrent import config
from genes.qbittorrent.facts import CONFIG_FILE
from genes.vpn_client.decide import unsafe_mode_gauge
from genes.vpn_client.facts import EgressSettings


def test_first_runs_mount_storage_then_configure_and_start() -> None:
    qbit = QBittorrent()

    assert qbit.run().pod_outdated
    report = qbit.settle()

    assert report.blocked == ()
    assert qbit.running
    assert config.password_matches(qbit.conf(), qbit.password)
    assert qbit.app.fakes.files.owners[
        "qbittorrent", "/config/qBittorrent/config/qBittorrent.conf"
    ] == (
        1001,
        1002,
    )
    assert qbit.api.preferences == {
        "save_path": "/data/torrents",
        "auto_tmm_enabled": True,
        "torrent_changed_tmm_enabled": True,
        "category_changed_tmm_enabled": True,
        "save_path_changed_tmm_enabled": True,
    }


def test_nothing_is_written_when_nothing_changed() -> None:
    qbit = QBittorrent()
    qbit.manage("radarr")
    qbit.settle()
    writes, posts = qbit.app.fakes.writes, len(qbit.api.posts)

    qbit.run()

    assert qbit.app.fakes.writes == writes
    assert len(qbit.api.posts) == posts


def test_the_login_changes_through_the_api_while_the_app_runs() -> None:
    qbit = QBittorrent()
    qbit.settle()
    old = qbit.conf()

    qbit.run(rotate=["credentials"])
    qbit.settle()

    assert qbit.conf() != old
    assert config.password_matches(qbit.conf(), qbit.password)
    assert sum("web_ui_password" in post[1]["json"] for post in qbit.api.posts) == 1


def test_the_login_changes_in_the_file_while_the_app_is_stopped() -> None:
    qbit = QBittorrent()
    qbit.settle()
    posts = len(qbit.api.posts)
    qbit.app.fakes.services.up.clear()

    qbit.run(rotate=["credentials"])

    assert config.password_matches(qbit.conf(), qbit.password)
    assert len(qbit.api.posts) == posts


def _section(content: str, name: str) -> dict[str, str]:
    found = re.search(rf"^\[{name}\]\n((?:(?!\[).*\n?)*)", content, re.MULTILINE)
    lines = found[1].splitlines() if found else []
    return dict(line.split("=", 1) for line in lines if "=" in line)


def test_a_login_in_the_old_place_moves_to_webui_without_changing_it() -> None:
    qbit = QBittorrent()
    qbit.settle()
    hashed = config.generate_hash(qbit.password)
    files = qbit.app.fakes.files
    files.content["qbittorrent", CONFIG_FILE] = (
        f"[Preferences]\nWebUI\\Username=charmarr\nWebUI\\Password_PBKDF2={hashed}\n"
    )
    posts = len(qbit.api.posts)

    qbit.settle()

    assert _section(qbit.conf(), "WebUI")["Password_PBKDF2"] == hashed
    assert _section(qbit.conf(), "WebUI")["Username"] == "charmarr"
    assert "WebUI\\Password_PBKDF2" not in _section(qbit.conf(), "Preferences")
    assert not [p for p in qbit.api.posts[posts:] if "web_ui_password" in p[1].get("json", "")]
    writes, posts = qbit.app.fakes.writes, len(qbit.api.posts)

    qbit.settle()

    assert qbit.app.fakes.writes == writes
    assert len(qbit.api.posts) == posts


def test_a_refused_post_is_a_failure_and_tried_again() -> None:
    qbit = QBittorrent()
    qbit.manage("radarr")
    qbit.settle()
    qbit.api.refusing = True
    qbit.api.categories.clear()

    report = qbit.run()

    assert report.failures
    assert "qBittorrent answered 500" in report.failures[0].reason
    qbit.api.refusing = False
    qbit.run()
    assert "radarr" in qbit.api.categories


def test_waits_for_the_app_to_answer() -> None:
    qbit = QBittorrent()
    qbit.settle()
    posts = len(qbit.api.posts)
    qbit.api.down = True

    report = qbit.run()

    assert "Waiting for workload" in report.waiting
    assert len(qbit.api.posts) == posts


def test_without_a_vpn_nothing_runs_unless_unsafe_mode_is_on() -> None:
    qbit = QBittorrent(unsafe=False)

    report = qbit.settle()

    assert report.blocked == ("Waiting for vpn-gateway relation (or set unsafe-mode=true)",)
    assert not qbit.running
    assert qbit.conf() == ""


def test_the_gauge_shows_unsafe_mode() -> None:
    for unsafe in (True, False):
        (metric,) = unsafe_mode_gauge(EgressSettings(unsafe_mode=unsafe)).effects
        assert metric.samples[0].value == int(unsafe)  # type: ignore[union-attr]


def test_only_qbittorrent_decides_readiness_never_its_exporter() -> None:
    qbit = QBittorrent()

    qbit.settle()

    plans = qbit.app.fakes.services.plans
    assert "qbittorrent-ready" in plans["qbittorrent"]["checks"]
    assert plans["qbittorrent-exporter"]["services"]
    assert not plans["qbittorrent-exporter"]["checks"]


@pytest.mark.parametrize(
    ("manager", "folder"),
    [("radarr", "movies"), ("sonarr", "tv"), ("lidarr", "music"), ("unheard-of", "other")],
)
def test_categories_are_named_after_the_app_and_filed_by_manager(
    manager: str, folder: str
) -> None:
    request = DownloadClientRequest(manager=manager, instance_name="mine")
    peers = Peers[DownloadClientRequest](ready=(Peer(app="mine", data=request),))

    assert categories(peers, "/d") == {"mine": f"/d/{folder}"}


@pytest.mark.parametrize(
    ("content", "matches"),
    [
        (None, False),
        ("", False),
        ("[WebUI]\nPassword_PBKDF2=@ByteArray(!!:!!)\n", False),
        ("[WebUI]\nUsername=x\n", False),
        ("[Other]\nPassword_PBKDF2=@ByteArray(c2FsdA==:aGFzaA==)\n", False),
    ],
)
def test_a_missing_or_broken_hash_never_matches(content: str | None, matches: bool) -> None:
    assert config.password_matches(content, "any") is matches


def test_a_hash_matches_its_own_password_and_no_other_in_either_form() -> None:
    stored = config.generate_hash("secret")

    for line in (stored, f'"{stored}"'):
        for content in (
            f"[WebUI]\nPassword_PBKDF2={line}\n",
            f"[Preferences]\nWebUI\\Password_PBKDF2={line}\n",
        ):
            assert config.password_matches(content, "secret")
            assert not config.password_matches(content, "other")


def test_the_hash_in_webui_wins_over_an_old_copy() -> None:
    old, new = config.generate_hash("old"), config.generate_hash("new")
    content = f"[Preferences]\nWebUI\\Password_PBKDF2={old}\n[WebUI]\nPassword_PBKDF2={new}\n"

    assert config.password_matches(content, "new")
    assert not config.password_matches(content, "old")


def test_editing_sets_keys_in_webui_and_keeps_everything_else() -> None:
    content = "[BitTorrent]\nA=1\n\n[WebUI]\nB=2\nC=3\n"

    edited = config.edit(content, {"B": "9", "D": "4"})

    assert edited == "[BitTorrent]\nA=1\n\n[WebUI]\nD=4\nB=9\nC=3\n"
    assert config.edit(None, {"B": "9"}) == "[WebUI]\nB=9\n"
    assert config.edit("[Other]\nX=1\n", {"B": "9"}) == "[WebUI]\nB=9\n[Other]\nX=1\n"


def test_editing_drops_the_old_copy_of_a_key_only() -> None:
    content = "[Preferences]\nWebUI\\B=2\nWebUI\\Port=8080\nGeneral\\X=1\n[Other]\nWebUI\\B=5\n"

    edited = config.edit(content, {"B": "9"})

    assert edited == (
        "[WebUI]\nB=9\n[Preferences]\nWebUI\\Port=8080\nGeneral\\X=1\n[Other]\nWebUI\\B=5\n"
    )
