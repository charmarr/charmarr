# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import pytest
from plex_like import FRESH, Plex, token_in
from pydantic import SecretStr

from arrna import EffectFailed
from arrna.ports import PortError
from genes.plex import claim_server
from genes.plex.decide import CLAIMING, UNCLAIMED
from genes.plex.facts import PREFERENCES, Sections

URL = "http://plex.media.svc.cluster.local:32400"


def claimed(token: str = "claim-1") -> Plex:
    plex = Plex(claim_token=token)
    plex.settle()
    plex.api.start_for_the_first_time()
    plex.settle()
    return plex


def test_first_run_prepares_the_folders_and_starts_plex() -> None:
    plex = Plex()

    plex.settle()

    files = plex.fakes.files
    assert files.owners["plex", "/config/Library/Application Support"] == (1000, 1000)
    assert files.owners["plex", "/run/plex-temp"] == (1000, 1000)
    assert plex.fakes.services.running("plex", "plex")
    assert "plex:x:1000:1000" in (files.read("plex", "/etc/passwd") or "")
    plan = plex.fakes.services.plan("plex")["services"]["plex"]
    assert plan["environment"]["TZ"] == "Etc/UTC"
    assert (plan["user-id"], plan["group-id"]) == (1000, 1000)


def test_waits_for_plex_to_answer() -> None:
    plex = Plex()
    plex.settle()
    plex.api.down = True

    assert plex.run().waiting == ("Waiting for workload",)


def test_without_a_claim_token_it_waits_for_one() -> None:
    plex = Plex()
    plex.settle()
    plex.api.start_for_the_first_time()

    assert plex.run().waiting == (UNCLAIMED,)
    assert plex.api.exchanged == []


def test_the_claim_token_is_exchanged_once() -> None:
    plex = claimed()

    assert token_in(plex.api.preferences()) == "online-1"
    assert plex.run().waiting == ()
    assert plex.api.exchanged == ["claim-1"]


def test_a_claim_token_waits_until_plex_has_made_its_identity() -> None:
    plex = Plex(claim_token=" claim-1 ")
    plex.settle()

    assert plex.run().waiting == (CLAIMING,)
    assert plex.api.exchanged == []


def test_a_token_plex_tv_refuses_is_reported_and_retried() -> None:
    plex = claimed("wrong")

    report = plex.run()

    assert token_in(plex.api.preferences()) is None
    assert report.waiting[0] == CLAIMING
    assert "Failed to exchange claim token" in report.waiting[1]
    assert "wrong" not in str(report)
    assert set(plex.api.exchanged) == {"wrong"}


def test_plex_tv_being_unreachable_is_reported_without_the_token() -> None:
    plex = Plex(claim_token="claim-1")
    plex.settle()
    plex.api.start_for_the_first_time()
    plex.api.plex_tv_down = True

    report = plex.run()

    assert "Failed to reach plex.tv" in report.waiting[1]
    assert "claim-1" not in str(report)


def test_a_claimed_server_ignores_the_claim_token() -> None:
    plex = Plex(claim_token="claim-1")
    plex.settle()
    plex.api.start_for_the_first_time(FRESH.replace("/>", ' PlexOnlineToken="online-0"/>'))

    report = plex.run()

    assert plex.api.exchanged == []
    assert report.waiting == ()


def test_the_internal_url_joins_the_connections_the_user_set() -> None:
    plex = Plex()
    plex.settle()
    plex.api.start_for_the_first_time(FRESH.replace("/>", ' customConnections="https://a.org"/>'))

    plex.settle()
    before = plex.fakes.writes
    plex.run()

    assert f'customConnections="https://a.org,{URL}"' in plex.api.preferences()
    assert plex.fakes.writes == before


def test_the_internal_url_is_added_when_there_were_no_connections() -> None:
    plex = Plex()
    plex.settle()
    plex.api.start_for_the_first_time()

    plex.settle()

    assert f'customConnections="{URL}"' in plex.api.preferences()


def test_a_library_for_each_root_folder_once() -> None:
    plex = claimed()
    plex.relate_manager("radarr", "radarr", "/data/media/movies")
    plex.relate_manager("sonarr-anime", "sonarr", "/data/media/anime", variant="anime")
    plex.relate_manager("radarr-2", "radarr", "/data/media/movies")

    plex.settle()
    plex.run()

    assert [(c["name"], c["type"], c["location"]) for c in plex.api.created] == [
        ("Anime", "show", "/data/media/anime"),
        ("Movies", "movie", "/data/media/movies"),
    ]
    assert plex.api.created[0]["agent"] == "tv.plex.agents.series"
    assert plex.api.created[1]["scanner"] == "Plex Movie"


def test_a_folder_that_has_a_library_gets_none() -> None:
    plex = claimed()
    plex.api.sections = [{"name": "Mine", "type": "movie", "location": "/data/media/movies"}]
    plex.relate_manager("radarr", "radarr", "/data/media/movies")

    plex.settle()

    assert plex.api.created == []


def test_libraries_wait_for_the_claim() -> None:
    plex = Plex()
    plex.settle()
    plex.api.start_for_the_first_time()
    plex.relate_manager("radarr", "radarr", "/data/media/movies")

    plex.settle()

    assert plex.api.created == []


def test_a_library_list_that_is_not_xml_is_not_an_answer() -> None:
    plex = claimed()
    plex.api.broken_list = True
    plex.relate_manager("radarr", "radarr", "/data/media/movies")

    report = plex.run()

    assert "The library list is not XML" in report.waiting
    assert plex.api.created == []
    with pytest.raises(PortError):
        Sections.parse("not xml")


def test_the_exporter_reads_plex_with_the_servers_token() -> None:
    plex = claimed()

    service = plex.fakes.services.plan("plex-exporter")["services"]["plex-exporter"]
    assert service["environment"] == {
        "PLEX_ADDR": "http://localhost:32400",
        "PLEX_TOKEN": "online-1",
        "PORT": "9594",
    }
    assert service["working-dir"] == "/srv"


def test_only_plex_decides_readiness_never_its_exporter() -> None:
    plex = claimed()

    plans = plex.fakes.services.plans
    assert "plex-ready" in plans["plex"]["checks"]
    assert plans["plex-exporter"]["services"]
    assert not plans["plex-exporter"]["checks"]


def test_the_readiness_check_asks_plex_for_its_identity() -> None:
    plex = Plex()
    plex.settle()

    check = plex.fakes.services.plan("plex")["checks"]["plex-ready"]
    assert check["http"] == {"url": "http://localhost:32400/identity"}
    assert check["timeout"] == "5s"


def test_it_tells_request_managers_where_plex_is() -> None:
    plex = Plex()

    plex.settle()

    assert plex.fakes.relations.published["media-server"] == {
        "name": "plex",
        "api_url": URL,
        "web_url": None,
        "server": "plex",
        "credentials_secret_id": None,
    }


def test_claiming_by_hand_replaces_the_account_and_leaves_the_rest() -> None:
    plex = claimed()
    before = plex.api.preferences()

    done = claim_server(
        plex.fakes.files,
        plex.fakes.http,
        SecretStr("claim-2"),
        container="plex",
        path=PREFERENCES,
        force=True,
    )

    assert done
    assert plex.api.preferences() == before.replace("online-1", "online-2")


def test_claiming_by_hand_does_nothing_to_a_claimed_server_without_force() -> None:
    plex = claimed()

    done = claim_server(
        plex.fakes.files,
        plex.fakes.http,
        SecretStr("claim-2"),
        container="plex",
        path=PREFERENCES,
    )

    assert not done
    assert plex.api.exchanged == ["claim-1"]


def test_claiming_by_hand_needs_plex_to_have_started() -> None:
    plex = Plex()

    with pytest.raises(EffectFailed, match=r"Preferences\.xml not found"):
        claim_server(
            plex.fakes.files,
            plex.fakes.http,
            SecretStr("claim-1"),
            container="plex",
            path=PREFERENCES,
        )


def test_claiming_by_hand_needs_the_servers_identity() -> None:
    plex = Plex()
    plex.api.start_for_the_first_time("<Preferences/>")

    with pytest.raises(EffectFailed, match="ProcessedMachineIdentifier not found"):
        claim_server(
            plex.fakes.files,
            plex.fakes.http,
            SecretStr("claim-1"),
            container="plex",
            path=PREFERENCES,
        )
