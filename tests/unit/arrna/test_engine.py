# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import logging
from collections.abc import Callable
from datetime import timedelta
from random import Random

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import SecretStr, ValidationError

from arrna import (
    Absent,
    Blocked,
    Conflict,
    Containers,
    Credential,
    Desired,
    Effect,
    EffectFailed,
    Fact,
    Gene,
    Once,
    Phase,
    Previous,
    RecipeError,
    Unknown,
    Waiting,
    evaluate,
    teardown,
)
from arrna.effects import KubeObject, Metrics, MetricSample, OpenPorts, PodPart, RunService
from arrna.ports import HttpResponse, Memory, PortError
from arrna.testing import App
from example_genes import Key


class Note(Effect):
    """Appends its text to a journal, unless it is there already."""

    phase = Phase.API
    name: str
    text: str = ""

    @property
    def key(self) -> str:
        return self.name


class EarlyNote(Note):
    phase = Phase.FILES


class Journal:
    """Handlers that record what they were asked to do, and fail on request."""

    def __init__(self) -> None:
        self.entries: list[str] = []
        self.broken: dict[str, Exception] = {}

    def write(self, effect: Note) -> bool:
        if error := self.broken.get(effect.name):
            raise error
        line = f"{effect.name}{effect.text}"
        if line in self.entries:
            return False
        self.entries.append(line)
        return True

    def write_early(self, effect: EarlyNote) -> bool:
        return self.write(effect)

    def repeat(self, effect: Note) -> bool:
        """Like a job that is not worth checking first."""
        if error := self.broken.get(effect.name):
            raise error
        self.entries.append(effect.name)
        return True


@pytest.fixture
def journal() -> Journal:
    return Journal()


def wants(*effects: Effect | Absent | Once) -> Callable[[], Desired]:
    def decide() -> Desired:
        return Desired.of(*effects)

    return decide


def noting(journal: Journal, **genes: tuple[Effect | Absent | Once, ...]) -> list[Gene]:
    handlers = Gene(
        name="handlers", handlers={Note: journal.write, EarlyNote: journal.write_early}
    )
    return [handlers, *(Gene(name=n, decide=wants(*e)) for n, e in genes.items())]


# --- the loop


def test_app_converges_in_one_run_and_the_second_writes_nothing(app: App) -> None:
    first = app.run()

    assert first.settled and first.changed
    assert first.active == ("v1",)
    assert app.fakes.files.content["app", "/etc/key"] == "key-1"
    assert app.fakes.unit.open == {80}

    writes = app.fakes.writes
    second = app.run()

    assert not second.changed
    assert second.passes == 1
    assert app.fakes.writes == writes


def test_restarted_service_is_checked_again_before_its_api_is_used(app: App) -> None:
    app.run()
    app.fakes.http.calls.clear()
    app.fakes.services.up.clear()
    answer = app.fakes.http.answer
    readings: list[bool] = []

    def watch(method: str, url: str, body: object) -> HttpResponse:
        readings.append(url.endswith("version"))
        return answer(method, url, body)

    app.fakes.http.answer = watch
    app.run()

    assert readings[:2] == [True, True], "readiness is read in both passes before anything else"


def test_api_waits_for_the_next_pass_when_an_earlier_phase_changed_something(
    journal: Journal,
) -> None:
    app = App("a", noting(journal, g=(EarlyNote(name="file"), Note(name="call"))))

    report = app.run()

    assert journal.entries == ["file", "call"]
    assert report.passes == 3


def test_fighting_genes_stop_after_four_passes(
    journal: Journal, caplog: pytest.LogCaptureFixture
) -> None:
    app = App("a", [Gene(name="g", decide=wants(Note(name="x")), handlers={Note: journal.repeat})])

    report = app.run()

    assert report.passes == 4
    assert not report.settled
    assert "may be fighting" in caplog.text


def test_inert_changes_need_no_further_pass() -> None:
    app = App("a", [Gene(name="g", decide=wants(OpenPorts(ports=(1,))))])

    report = app.run()

    assert report.changed
    assert report.passes == 1


def test_only_genes_for_every_unit_run_without_leadership() -> None:
    genes = [
        Gene(name="leader", decide=wants(OpenPorts(ports=(1,)))),
        Gene(name="all", decide=wants(OpenPorts(ports=(2,))), every_unit=True),
    ]
    app = App("a", genes, leader=False)

    app.run()

    assert app.fakes.unit.open == {2}


def test_facts_are_worked_out_once_per_pass_and_only_if_needed() -> None:
    class Used(Fact): ...

    class Unused(Fact): ...

    calls: list[str] = []

    def used() -> Used:
        calls.append("used")
        return Used()

    def unused() -> Unused:
        calls.append("unused")
        return Unused()

    def one(fact: Used) -> Desired:
        return Desired()

    def two(fact: Used) -> Desired:
        return Desired()

    App("a", [Gene(name="g", observe=(used, unused), decide=(one, two))]).run()

    assert calls == ["used"]


# --- unknown and blocked


class Thing(Fact): ...


@pytest.mark.parametrize("state", [Unknown(reason="not yet"), Blocked(reason="fix me")])
def test_function_is_skipped_and_the_reason_surfaces(state: Fact) -> None:
    class Derived(Fact): ...

    def observe() -> Thing | Unknown | Blocked:
        return state  # type: ignore[return-value]

    def derive(thing: Thing) -> Derived:
        raise AssertionError("must not run")

    def decide(derived: Derived) -> Desired:
        raise AssertionError("must not run")

    report = App("a", [Gene(name="g", observe=observe, derive=derive, decide=decide)]).run()

    assert (report.waiting, report.blocked) in [(("not yet",), ()), ((), ("fix me",))]


def test_blocked_is_reported_before_unknown() -> None:
    class Other(Fact): ...

    def one() -> Thing | Unknown:
        return Unknown(reason="not yet")

    def two() -> Other | Blocked:
        return Blocked(reason="fix me")

    def decide(thing: Thing, other: Other) -> Desired:
        raise AssertionError("must not run")

    report = App("a", [Gene(name="g", derive=(one, two), decide=decide)]).run()

    assert report.blocked == ("fix me",)
    assert report.waiting == ()


def test_function_can_ask_to_run_without_a_fact() -> None:
    seen: list[Fact] = []

    def observe() -> Thing | Unknown:
        return Unknown(reason="not yet")

    def decide(thing: Thing | Unknown) -> Desired:
        seen.append(thing)
        return Desired.of(status=Waiting(reason="own words"))

    report = App("a", [Gene(name="g", observe=observe, decide=decide)]).run()

    assert seen == [Unknown(reason="not yet")]
    assert report.waiting == ("own words",)


def test_observing_an_unreachable_app_is_unknown(app: App) -> None:
    def refuse(method: str, url: str, body: object) -> HttpResponse:
        raise PortError("Connection refused")

    app.fakes.http.answer = refuse

    report = app.run()

    assert report.waiting == ("Connection refused",)
    assert ("app", "app") in app.fakes.services.up, "independent functions still run"


def test_base_fact_can_be_blocked(app: App) -> None:
    from example_genes import AppSettings

    base = {**app.base(), AppSettings: Blocked(reason="bad config")}

    assert app.run(base).blocked == ("bad config",)


def test_missing_base_fact_is_a_programming_error(app: App) -> None:
    from example_genes import AppSettings

    base = {k: v for k, v in app.base().items() if k is not AppSettings}

    with pytest.raises(RecipeError, match="No value was supplied for the base fact AppSettings"):
        app.run(base)


# --- merging and order

effects = st.lists(
    st.builds(Note, name=st.sampled_from("abc"), text=st.sampled_from("12")), max_size=4
)


@given(st.dictionaries(st.sampled_from(["g1", "g2", "g3"]), effects), st.randoms())
def test_result_does_not_depend_on_recipe_order(
    wanted: dict[str, list[Note]], random: Random
) -> None:
    def outcome(names: list[str]) -> set[str] | None:
        journal = Journal()
        genes = noting(journal, **{name: tuple(wanted[name]) for name in names})
        try:
            App("a", genes).run()
        except Conflict:
            return None
        assert len(journal.entries) == len(set(journal.entries)), "equal effects are merged"
        return set(journal.entries)

    names = list(wanted)
    shuffled = random.sample(names, len(names))
    texts: dict[str, set[str]] = {}
    for note in (n for notes in wanted.values() for n in notes):
        texts.setdefault(note.name, set()).add(note.text)

    assert outcome(names) == outcome(shuffled)
    assert (outcome(names) is None) == any(len(t) > 1 for t in texts.values())


def test_wanting_and_removing_the_same_thing_is_a_conflict(journal: Journal) -> None:
    genes = noting(journal, g1=(Note(name="x"),), g2=(Absent(effect=Note(name="x")),))

    with pytest.raises(Conflict, match=r"g1 and g2 want different things for Note\(x\)"):
        App("a", genes).run()


def test_effects_apply_in_recipe_order_and_then_in_listed_order(journal: Journal) -> None:
    genes = noting(
        journal, g1=(Note(name="z"), Note(name="a")), g2=(Note(name="m"), Note(name="b"))
    )

    App("a", genes).run()

    assert journal.entries == ["z", "a", "m", "b"]


# --- failures


@pytest.mark.parametrize("error", [EffectFailed("no luck"), PortError("no luck")])
def test_failure_skips_the_rest_of_that_gene_only(journal: Journal, error: Exception) -> None:
    journal.broken["bad"] = error
    genes = noting(
        journal, g1=(Note(name="ok"), Note(name="bad"), Note(name="skipped")), g2=(Note(name="b"),)
    )

    report = App("a", genes).run()

    assert journal.entries == ["ok", "b"]
    assert report.waiting == ("no luck",)
    assert [(f.gene, f.effect) for f in report.failures] == [("g1", "Note(bad)")]


def test_failure_can_ask_for_a_human(journal: Journal) -> None:
    journal.broken["bad"] = EffectFailed("resize refused", needs_human=True)

    report = App("a", noting(journal, g=(Note(name="bad"),))).run()

    assert report.blocked == ("resize refused",)
    assert report.waiting == ()


def test_failure_in_an_early_phase_ends_the_hook_after_that_phase(journal: Journal) -> None:
    journal.broken["bad"] = EffectFailed("no luck")
    genes = noting(
        journal, g1=(EarlyNote(name="bad"),), g2=(EarlyNote(name="file"), Note(name="call"))
    )

    report = App("a", genes).run()

    assert journal.entries == ["file"]
    assert not report.settled


def test_unexpected_exceptions_propagate(journal: Journal) -> None:
    journal.broken["bad"] = ZeroDivisionError()

    with pytest.raises(ZeroDivisionError):
        App("a", noting(journal, g=(Note(name="bad"),))).run()


def test_effect_in_an_unreachable_container_is_skipped(app: App) -> None:
    base = {**app.base(), Containers: Containers(reachable=frozenset())}

    report = app.run(base)

    assert "Waiting for container app" in report.waiting
    assert app.fakes.files.writes == 0


def test_effect_without_a_handler_is_a_programming_error() -> None:
    with pytest.raises(RecipeError, match="Nothing handles Note, wanted by g"):
        App("a", [Gene(name="g", decide=wants(Note(name="x")))]).run()


def test_removing_what_cannot_be_removed_is_a_programming_error(journal: Journal) -> None:
    with pytest.raises(RecipeError, match="cannot be removed"):
        App("a", noting(journal, g=(Absent(effect=Note(name="x")),))).run()


# --- credentials


def test_credential_is_created_once_and_replaced_on_rotation(app: App) -> None:
    app.run()
    app.run()
    assert app.fakes.secrets.stored == {"api-key": {"api-key": "key-1"}}
    restarts = len(app.fakes.services.restarts)

    app.run(rotate=["api-key"])

    assert app.fakes.secrets.stored == {"api-key": {"api-key": "key-2"}}
    assert app.fakes.files.content["app", "/etc/key"] == "key-2"
    assert len(app.fakes.services.restarts) == restarts + 1


def test_credential_waits_for_its_inputs() -> None:
    def thing() -> Thing | Unknown:
        return Unknown(reason="app not started")

    def create(thing: Thing) -> Key:
        raise AssertionError("must not run")

    def decide(key: Key) -> Desired:
        raise AssertionError("must not run")

    credential = Credential(label="api-key", fact=Key, create=create)
    app = App("a", [Gene(name="g", observe=thing, credentials=(credential,), decide=decide)])

    assert app.run().waiting == ("app not started",)
    assert app.fakes.secrets.stored == {}


def test_failed_rotation_keeps_the_old_value_and_the_app_running(app: App) -> None:
    def create(previous: Previous[Key]) -> Key:
        if previous.value:
            raise PortError("app refused")
        return Key(api_key=SecretStr("old"))

    def decide(key: Key) -> Desired:
        return Desired.of(RunService(container="c", name="s", command="/s"))

    credential = Credential(label="api-key", fact=Key, create=create)
    app = App("a", [Gene(name="g", credentials=(credential,), decide=decide)], containers=["c"])
    app.run()
    app.fakes.services.up.clear()

    report = app.run(rotate=["api-key"])

    assert report.waiting == ("app refused",)
    assert app.fakes.secrets.stored["api-key"] == {"api-key": "old"}
    assert app.fakes.services.running("c", "s")


def test_rotating_something_unknown_is_a_programming_error(app: App) -> None:
    with pytest.raises(RecipeError, match="unknown credentials: nope"):
        app.run(rotate=["nope"])


def test_other_units_never_create_credentials(app: App) -> None:
    genes = [gene.model_copy(update={"every_unit": True}) for gene in app.recipe.source]
    other = App("counter", genes, containers=["app"], leader=False)

    assert "Waiting for api-key" in other.run().waiting
    assert other.fakes.secrets.writes == 0


def test_secrets_never_reach_logs_or_reports(app: App, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)

    reports = [app.run(), app.run(rotate=["api-key"])]

    assert "key-1" not in caplog.text + str(reports)
    assert "key-2" not in caplog.text + str(reports)


def test_damaged_secret_does_not_leak_into_the_error(app: App) -> None:
    app.fakes.secrets.stored["api-key"] = {"wrong-field": "hunter2"}

    with pytest.raises(ValidationError) as error:
        app.run()

    assert "hunter2" not in str(error.value)


# --- Once


def once(journal: Journal, inputs: str = "1") -> App:
    effect = Once(
        name="sync", effect=Note(name="ran"), inputs=(inputs,), max_age=timedelta(days=1)
    )
    return App("a", [Gene(name="g", decide=wants(effect), handlers={Note: journal.repeat})])


def test_once_runs_a_single_time(journal: Journal) -> None:
    app = once(journal)
    app.run()
    app.run()

    assert journal.entries == ["ran"]


def test_once_runs_again_after_max_age(journal: Journal) -> None:
    app = once(journal)
    app.run()
    app.fakes.clock.advance(timedelta(hours=23))
    app.run()
    assert journal.entries == ["ran"]

    app.fakes.clock.advance(timedelta(hours=1))
    app.run()
    assert journal.entries == ["ran", "ran"]


def test_once_runs_again_for_other_inputs(journal: Journal) -> None:
    before, after = once(journal, "1"), once(journal, "2")
    before.run()
    after.fakes = before.fakes
    after.run()

    assert journal.entries == ["ran", "ran"]


def test_once_runs_again_after_a_failure(journal: Journal) -> None:
    app = once(journal)
    journal.broken["ran"] = EffectFailed("no luck")
    app.run()
    journal.broken.clear()
    app.run()

    assert journal.entries == ["ran"]


def test_once_cannot_hold_a_collected_effect() -> None:
    effect = Once(name="x", effect=OpenPorts(ports=(1,)), inputs=())

    with pytest.raises(RecipeError, match="cannot be used in Once"):
        App("a", [Gene(name="g", decide=wants(effect))]).run()


def test_once_can_be_repeated_on_request(journal: Journal) -> None:
    app = once(journal)
    app.run()
    app.run(rerun=["sync"])

    assert journal.entries == ["ran", "ran"]


def test_once_survives_a_damaged_note(journal: Journal) -> None:
    app = once(journal)
    app.fakes.memory.notes["sync"] = "{"
    app.run()

    assert journal.entries == ["ran"]


def test_once_needs_a_config_volume(journal: Journal, monkeypatch: pytest.MonkeyPatch) -> None:
    app = once(journal)
    ports = app.fakes.ports()
    del ports[Memory]
    monkeypatch.setattr(app.fakes, "ports", lambda: ports)

    with pytest.raises(RecipeError, match="needs a config volume"):
        app.run()


# --- the pod


def test_pod_parts_make_one_patch_and_the_hook_ends_until_the_new_pod_runs(
    journal: Journal,
) -> None:
    volume = PodPart(kind="volume", name="media", value={"emptyDir": {}})
    mount = PodPart(kind="mount", target="app", name="/data", value={"name": "media"})
    genes = noting(journal, g1=(volume, Note(name="late")), g2=(mount,))
    app = App("a", genes, containers=["app"])

    first = app.run()

    assert len(app.fakes.kube.patches) == 1
    assert first.pod_outdated
    assert first.waiting == ("Waiting for the pod to restart",)
    assert journal.entries == []

    again = app.run()
    assert again.pod_outdated and not again.changed

    app.fakes.kube.restart_pod("a")
    last = app.run()

    assert last.settled and not last.pod_outdated
    assert journal.entries == ["late"]
    assert len(app.fakes.kube.patches) == 1


# --- evaluate and teardown


def test_evaluate_reports_without_changing_anything(app: App) -> None:
    report = evaluate(app.recipe, app.base(), app.fakes.ports())

    assert report.waiting == ("Waiting for api-key",)
    assert app.fakes.writes == 0

    app.run()
    writes = app.fakes.writes
    assert evaluate(app.recipe, app.base(), app.fakes.ports()).active == ("v1",)
    assert app.fakes.writes == writes


def test_evaluate_mentions_containers_and_outdated_pods() -> None:
    part = PodPart(kind="annotation", name="x", value="1")
    service = RunService(container="c", name="s", command="/s")
    app = App("a", [Gene(name="g", decide=wants(part, service))], containers=["c"])
    app.run()
    base = {**app.base(), Containers: Containers(reachable=frozenset())}

    report = evaluate(app.recipe, base, app.fakes.ports())

    assert report.waiting == ("Waiting for container c", "Waiting for the pod to restart")


def test_the_pod_restarts_after_the_objects_it_reads() -> None:
    config = KubeObject(
        manifest={"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "c"}}
    )
    part = PodPart(kind="annotation", name="hash-of-c", value="1")
    app = App("a", [Gene(name="g1", decide=wants(part)), Gene(name="g2", decide=wants(config))])
    kube = app.fakes.kube
    order: list[str] = []
    apply, patch = kube.apply, kube.patch
    kube.apply = lambda manifest: order.append(manifest["kind"]) or apply(manifest)  # type: ignore[method-assign]
    kube.patch = lambda *args: order.append(args[1]) or patch(*args)  # type: ignore[method-assign]

    app.run()

    assert order == ["ConfigMap", "StatefulSet"]


def test_teardown_applies_only_teardown_functions() -> None:
    claim = KubeObject(
        manifest={"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "c"}}
    )
    gene = Gene(name="g", decide=wants(claim), teardown=wants(Absent(effect=claim)))
    app = App("a", [gene])
    app.run()
    assert ("ConfigMap", "c") in app.fakes.kube.objects

    report = teardown(app.recipe, app.base(), app.fakes.ports())

    assert report.changed and report.settled
    assert ("ConfigMap", "c") not in app.fakes.kube.objects


def test_metrics_of_several_genes_end_up_in_one_file() -> None:
    one = Metrics(name="one", help="First", samples=(MetricSample(value=1),))
    two = Metrics(name="two", help="2nd", samples=(MetricSample(value=2, labels={"a": 'x"y'}),))
    app = App("a", [Gene(name="g1", decide=wants(one)), Gene(name="g2", decide=wants(two))])

    app.run()

    assert app.fakes.process.files["metrics.prom"] == (
        "# HELP one First\n# TYPE one gauge\none 1.0\n"
        '# HELP two 2nd\n# TYPE two gauge\ntwo{a="x\\"y"} 2.0\n'
    )


class Later(Fact):
    pass


def later() -> Later | Unknown:
    return Unknown(reason="Waiting for the app")


def after_later(later: Later) -> Desired:
    return Desired()


def test_unreachable_container_is_named_before_the_waits_it_causes() -> None:
    service = RunService(container="c", name="s", command="/s")
    genes = [
        Gene(name="later", derive=later, decide=after_later),
        Gene(name="service", decide=wants(service)),
    ]
    app = App("a", genes, containers=["c"])
    base = {**app.base(), Containers: Containers(reachable=frozenset())}

    report = app.run(base)

    assert report.waiting == ("Waiting for container c", "Waiting for the app")
