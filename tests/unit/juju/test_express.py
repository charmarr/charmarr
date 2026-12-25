# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import json
from dataclasses import replace
from typing import Any

import ops
import pytest
from ops import testing

import arrna.juju._charm as adapter
import arrna.juju.secrets as secrets
from _toy import RECIPE
from arrna import Active, Desired, Fact, Gene, Offer, Report
from arrna.juju import charm_class
from arrna.juju._charm import RESTART_WAIT
from toy_harness import MANIFEST, Toy, published


def web(state: testing.State) -> testing.Container:
    return state.get_container("web")


def key_secret(state: testing.State) -> testing.Secret:
    return state.get_secret(label="api-key")


def key(state: testing.State) -> str:
    secret = key_secret(state)
    return (secret.latest_content or secret.tracked_content)["api-key"]


# --- the loop


def test_first_hook_patches_the_pod_and_the_next_one_goes_active(toy: Toy) -> None:
    state = toy.run(toy.context.on.config_changed(), toy.state())
    assert state.unit_status == testing.WaitingStatus("Waiting for the pod to restart")
    assert len(toy.kube.patches) == 1
    assert sum(toy.slept) == RESTART_WAIT, "the hook must wait for the restart to kill it"

    toy.kube.restart_pod("toy")
    state = toy.run(toy.context.on.update_status(), state)
    assert sum(toy.slept) == RESTART_WAIT, "a current pod must not wait"

    assert state.unit_status == testing.ActiveStatus("Serving hello")
    assert state.opened_ports == {testing.TCPPort(8080)}
    assert web(state).service_statuses["web"] == ops.pebble.ServiceStatus.ACTIVE
    assert (toy.config / "key").read_text() == key(state)


def test_a_hook_waits_even_once_its_own_change_starts_the_deletion(
    toy: Toy, monkeypatch: pytest.MonkeyPatch
) -> None:
    def kubernetes_deletes(seconds: float) -> None:
        toy.slept.append(seconds)
        toy.kube.objects["Pod", "toy-0"]["metadata"]["deletionTimestamp"] = "2026-12-25T00:00Z"

    monkeypatch.setattr(adapter.time, "sleep", kubernetes_deletes)
    patch = toy.kube.patch

    def deleted_once_patched(*args: Any, **kwargs: Any) -> Any:
        toy.kube.objects["Pod", "toy-0"]["metadata"]["deletionTimestamp"] = "2026-12-25T00:00Z"
        return patch(*args, **kwargs)

    monkeypatch.setattr(toy.kube, "patch", deleted_once_patched)

    toy.run(toy.context.on.config_changed(), toy.state())

    assert sum(toy.slept) == RESTART_WAIT


def test_a_hook_in_a_pod_being_deleted_never_waits(toy: Toy) -> None:
    toy.kube.objects["Pod", "toy-0"]["metadata"]["deletionTimestamp"] = "2026-12-25T00:00Z"

    toy.run(toy.context.on.config_changed(), toy.state())

    assert len(toy.kube.patches) == 1
    assert toy.slept == []


def test_hooks_after_stop_never_wait(toy: Toy) -> None:
    toy.run(toy.context.on.stop(), toy.state())

    toy.run(toy.context.on.config_changed(), toy.state())

    assert toy.slept == []


def test_a_unit_that_stopped_never_waits(toy: Toy) -> None:
    with toy.context(toy.context.on.stop(), toy.state()) as manager:
        manager.run()
        manager.charm._wait_for_restart()  # type: ignore[attr-defined]

    assert toy.slept == []


def test_a_hook_without_news_writes_nothing(toy: Toy) -> None:
    relation = testing.Relation("server")
    settled = toy.settle(toy.state(relations={relation}))
    writes = toy.kube.writes + toy.process.writes

    again = toy.run(toy.context.on.update_status(), settled)

    assert toy.kube.writes + toy.process.writes == writes
    assert again.get_relation(relation.id) == settled.get_relation(relation.id)
    assert web(again).layers == web(settled).layers


def test_libraries_are_up_to_date_before_the_loop_runs_once(
    toy: Toy, monkeypatch: pytest.MonkeyPatch
) -> None:
    order: list[str] = []

    class Ready(ops.EventBase): ...

    class LibraryEvents(ops.ObjectEvents):
        ready = ops.EventSource(Ready)

    class Library(ops.Object):
        on = LibraryEvents()  # type: ignore[assignment]

        def __init__(self, charm: ops.CharmBase) -> None:
            super().__init__(charm, "library")
            self.framework.observe(charm.on["server"].relation_changed, self._changed)

        def _changed(self, _: ops.EventBase) -> None:
            order.append("library")
            self.on.ready.emit()

    engine_run = adapter.run

    def record(*args: Any, **options: Any) -> Report:
        order.append("loop")
        return engine_run(*args, **options)

    monkeypatch.setattr(adapter, "run", record)
    gene = Gene(name="library", offers=(Offer(endpoint="server", create=Library),))
    context = testing.Context(charm_class([gene]), meta={"name": "toy", **_only("provides")})
    relation = testing.Relation("server")

    context.run(
        context.on.relation_changed(relation), testing.State(relations={relation}, leader=True)
    )

    assert order == ["library", "loop"]


def _only(*sections: str) -> dict[str, object]:
    return {section: MANIFEST[section] for section in sections}


def test_a_library_can_provide_a_fact() -> None:
    class Address(Fact):
        url: str

    class Library(ops.Object):
        url = "http://proxy"

    def create(charm: ops.CharmBase) -> Library:
        return Library(charm, "library")

    def read(library: Library) -> Address:
        return Address(url=library.url)

    def decide(address: Address) -> Desired:
        return Desired.of(status=Active(message=address.url))

    gene = Gene(
        name="proxy", offers=(Offer(endpoint="x", create=create, read=read),), decide=decide
    )
    context = testing.Context(charm_class([gene]), meta={"name": "toy"})

    state = context.run(context.on.start(), testing.State(leader=True))

    assert state.unit_status == testing.ActiveStatus("http://proxy")


# --- leaving


@pytest.mark.parametrize("event", ["stop", "update_status"])
def test_nothing_is_created_while_the_application_is_removed(toy: Toy, event: str) -> None:
    state = toy.state(planned_units=0)

    result = toy.run(getattr(toy.context.on, event)(), state)

    assert toy.kube.writes == 0
    assert not result.secrets
    assert not web(result).layers


def test_remove_runs_only_the_teardown(toy: Toy) -> None:
    state = toy.settle(toy.state())
    assert ("ConfigMap", "toy-note") in toy.kube.objects
    patches = len(toy.kube.patches)

    toy.run(toy.context.on.remove(), replace(state, planned_units=0))

    assert ("ConfigMap", "toy-note") not in toy.kube.objects
    assert len(toy.kube.patches) == patches


# --- status


def test_status_without_the_loop_is_worked_out_without_writing(toy: Toy) -> None:
    state = toy.run(toy.context.on.action("ping"), toy.state())

    assert toy.context.action_results == {"result": "pong from toy/0"}
    assert state.unit_status == testing.WaitingStatus("Waiting for api-key")
    assert toy.kube.writes == 0


def test_other_units_stand_by_but_are_never_ready(toy: Toy) -> None:
    alone = toy.run(toy.context.on.update_status(), toy.state(leader=False))
    scaled = toy.run(toy.context.on.update_status(), toy.state(leader=False, planned_units=2))

    assert alone.unit_status == testing.WaitingStatus("Standby (non-leader)")
    assert scaled.unit_status == testing.BlockedStatus(
        "Scaling not supported - only leader runs workload"
    )
    assert "web-ready" in web(scaled).plan.checks
    assert not web(scaled).plan.services


def test_unreachable_container_is_waited_for(toy: Toy) -> None:
    container = testing.Container("web", can_connect=False)

    state = toy.run(toy.context.on.config_changed(), toy.state(containers={container}))

    assert isinstance(state.unit_status, testing.WaitingStatus)


# --- relations


def test_publishes_the_agreed_format_and_grants_the_secret(toy: Toy) -> None:
    relation = testing.Relation("server")

    state = toy.settle(toy.state(relations={relation}))

    secret = key_secret(state)
    assert published(state, relation) == {
        "url": f"http://toy.{state.model.name}.svc.cluster.local:8080",
        "api_key_secret_id": secret.id,
    }
    assert ", " not in state.get_relation(relation.id).local_app_data["config"]
    assert secret.remote_grants == {relation.id: {"remote"}}


def backend(secret_id: str, **data: object) -> testing.Relation:
    content = {"url": "http://other", "api_key_secret_id": secret_id, **data}
    return testing.Relation(
        "backend", remote_app_name="other", remote_app_data={"config": json.dumps(content)}
    )


def backends(toy: Toy) -> str:
    return (toy.config / "www" / "backends").read_text()


def test_reads_what_related_apps_share(toy: Toy) -> None:
    secret = testing.Secret({"api-key": "12345"})
    toy.settle(toy.state(relations={backend(secret.id)}, secrets={secret}))

    assert backends(toy) == "other http://other 5"


@pytest.mark.parametrize("bad", [{"url": 5}, {"api_key_secret_id": "secret:unknown"}])
def test_related_app_without_usable_data_is_pending(
    toy: Toy, bad: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    from _toy import ServerData
    from arrna import Peers

    relation = backend("secret:unknown", **bad)
    context = toy.context
    with context(context.on.update_status(), toy.state(relations={relation})) as manager:
        peers = manager.charm._facts[Peers[ServerData]]  # type: ignore[attr-defined]

    assert peers == Peers[ServerData](ready=(), pending=True)


def test_departing_relation_is_already_gone(toy: Toy) -> None:
    secret = testing.Secret({"api-key": "12345"})
    relation = backend(secret.id)
    state = toy.settle(toy.state(relations={relation}, secrets={secret}))

    state = toy.run(toy.context.on.relation_broken(state.get_relation(relation.id)), state)

    assert backends(toy) == ""


# --- settings


def test_bad_option_blocks_and_says_which(toy: Toy) -> None:
    state = toy.run(toy.context.on.config_changed(), toy.state(config={"greeting": "x" * 21}))

    assert state.unit_status == testing.BlockedStatus(
        "Invalid option greeting: String should have at most 20 characters"
    )


def test_user_secret_reaches_the_app_and_blocks_if_not_granted(toy: Toy) -> None:
    secret = testing.Secret({"password": "hunter2"})
    config = {"password": secret.id}

    denied = toy.run(toy.context.on.config_changed(), toy.state(config=config))
    granted = toy.settle(toy.state(config=config, secrets={secret}))

    assert denied.unit_status == testing.BlockedStatus(
        "Cannot read the secret in option password. Grant it to toy"
    )
    assert web(granted).plan.services["web"].environment["PASSWORD"] == "hunter2"
    assert not [log for log in toy.context.juju_log if "hunter2" in log.message]


# --- credentials


def test_rotation_event_replaces_the_key_everywhere_in_one_hook(toy: Toy) -> None:
    state = toy.settle(toy.state())
    before = key(state)

    state = toy.run(toy.context.on.secret_rotate(key_secret(state)), state)

    assert key(state) != before
    assert (toy.config / "key").read_text() == key(state)


def test_rotation_policy_follows_the_config_in_both_directions(toy: Toy) -> None:
    def policy(state: testing.State) -> ops.SecretRotate | None:
        return key_secret(state).rotate

    state = toy.settle(toy.state(config={"api-key-rotation": "daily"}))
    assert policy(state) == ops.SecretRotate.DAILY

    state = toy.run(toy.context.on.config_changed(), replace(state, config={}))
    assert policy(state) == ops.SecretRotate.NEVER


def test_unreadable_own_secret_fails_the_hook_instead_of_replacing_it(
    toy: Toy, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = toy.settle(toy.state())

    def fail(*_: object, **__: object) -> None:
        raise ops.ModelError("controller is busy")

    monkeypatch.setattr(secrets, "_latest", fail)

    with pytest.raises(testing.errors.UncaughtCharmError):
        toy.run(toy.context.on.update_status(), state)


# --- actions


def test_rotate_action(toy: Toy) -> None:
    state = toy.settle(toy.state())
    before = key(state)

    state = toy.run(toy.context.on.action("rotate-api-key"), state)

    assert key(state) != before
    assert toy.context.action_results == {"result": "Done"}


def test_rerun_action_repeats_the_work_or_says_when(toy: Toy) -> None:
    def stamps() -> int:
        return len((toy.config / "www" / "stamps").read_text().splitlines())

    state = toy.settle(toy.state())
    assert stamps() == 1

    state = toy.run(toy.context.on.action("stamp"), state)
    assert stamps() == 2
    assert toy.context.action_results == {"result": "Done"}

    toy.app_is_down()
    toy.run(toy.context.on.action("stamp"), state)
    assert toy.context.action_results == {
        "result": "Will run as soon as possible: Connection refused"
    }


def test_actions_need_the_leader(toy: Toy) -> None:
    with pytest.raises(testing.ActionFailed, match="only run on the leader"):
        toy.run(toy.context.on.action("rotate-api-key"), toy.state(leader=False))


def test_toy_recipe_has_no_wiring_mistakes() -> None:
    charm_class(RECIPE)
