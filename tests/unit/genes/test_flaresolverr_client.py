# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from typing import Any

from prowlarr_like import Prowlarr

FLARE = {"url": "http://flaresolverr.media.svc.cluster.local:8191"}


def proxies(prowlarr: Prowlarr) -> list[tuple[str, str, list[str]]]:
    labels = {tag["id"]: tag["label"] for tag in prowlarr.api.tags}
    return [
        (
            p["implementation"],
            {f["name"]: f["value"] for f in p["fields"]}["host"],
            [labels[t] for t in p["tags"]],
        )
        for p in prowlarr.api.proxies.values()
    ]


def with_flaresolverr(prowlarr: Prowlarr, data: dict[str, Any] | str = FLARE) -> Prowlarr:
    prowlarr.relate("flaresolverr", "flaresolverr", data)
    prowlarr.settle()
    return prowlarr


def test_flaresolverr_is_added_as_a_tagged_proxy(prowlarr: Prowlarr) -> None:
    with_flaresolverr(prowlarr)

    assert proxies(prowlarr) == [("FlareSolverr", FLARE["url"], ["flaresolverr"])]


def test_a_second_run_writes_nothing(prowlarr: Prowlarr) -> None:
    with_flaresolverr(prowlarr)
    writes = prowlarr.fakes.http.writes

    prowlarr.run()

    assert prowlarr.fakes.http.writes == writes


def test_a_post_saved_after_it_timed_out_leaves_one_proxy(prowlarr: Prowlarr) -> None:
    prowlarr.api.timed_out_posts = 1

    with_flaresolverr(prowlarr)

    assert prowlarr.api.timed_out_posts == 0
    assert proxies(prowlarr) == [("FlareSolverr", FLARE["url"], ["flaresolverr"])]


def test_a_moved_flaresolverr_is_updated_in_place(prowlarr: Prowlarr) -> None:
    with_flaresolverr(prowlarr)
    before = list(prowlarr.api.proxies)

    with_flaresolverr(prowlarr, {"url": "http://flare:9000"})

    assert proxies(prowlarr) == [("FlareSolverr", "http://flare:9000", ["flaresolverr"])]
    assert list(prowlarr.api.proxies) == before
    assert len(prowlarr.api.tags) == 1


def test_a_refused_update_is_tried_once_and_the_proxy_recreated(prowlarr: Prowlarr) -> None:
    with_flaresolverr(prowlarr)
    before = list(prowlarr.api.proxies)
    prowlarr.api.proxy_update_status = 400

    with_flaresolverr(prowlarr, {"url": "http://flare:9000"})

    assert prowlarr.api.proxy_update_attempts == 1
    assert proxies(prowlarr) == [("FlareSolverr", "http://flare:9000", ["flaresolverr"])]
    assert list(prowlarr.api.proxies) != before


def test_another_error_leaves_the_proxy_and_is_reported(prowlarr: Prowlarr) -> None:
    with_flaresolverr(prowlarr)
    prowlarr.api.proxy_update_status = 500
    prowlarr.relate("flaresolverr", "flaresolverr", {"url": "http://flare:9000"})

    report = prowlarr.run()

    assert [f.effect for f in report.failures] == ["FlareProxy"]
    assert proxies(prowlarr) == [("FlareSolverr", FLARE["url"], ["flaresolverr"])]


def test_the_proxy_gets_its_tag_back(prowlarr: Prowlarr) -> None:
    with_flaresolverr(prowlarr)
    for proxy in prowlarr.api.proxies.values():
        proxy["tags"] = []

    prowlarr.run()

    assert proxies(prowlarr) == [("FlareSolverr", FLARE["url"], ["flaresolverr"])]


def test_removing_flaresolverr_removes_the_proxy(prowlarr: Prowlarr) -> None:
    with_flaresolverr(prowlarr)

    prowlarr.unrelate("flaresolverr", "flaresolverr")
    prowlarr.settle()

    assert prowlarr.api.proxies == {}


def test_other_proxies_are_left_alone(prowlarr: Prowlarr) -> None:
    prowlarr.api.proxies[99] = {"id": 99, "implementation": "Http", "fields": [], "tags": []}

    with_flaresolverr(prowlarr)
    prowlarr.unrelate("flaresolverr", "flaresolverr")
    prowlarr.settle()

    assert list(prowlarr.api.proxies) == [99]


def test_unreadable_data_does_not_remove_the_proxy(prowlarr: Prowlarr) -> None:
    with_flaresolverr(prowlarr)

    prowlarr.relate("flaresolverr", "flaresolverr", "{not json")
    prowlarr.settle()

    assert proxies(prowlarr) == [("FlareSolverr", FLARE["url"], ["flaresolverr"])]
