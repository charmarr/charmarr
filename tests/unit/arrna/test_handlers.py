# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Each handler makes its effect true, writes nothing the second time, and undoes it."""

from typing import Any

import pytest
from pydantic import BaseModel, SecretStr

from arrna import Absent, Desired, Effect, Gene
from arrna.effects import (
    EnsureDir,
    EnsureOwner,
    EnsureUser,
    KubeObject,
    PodPart,
    Publish,
    ReadyCheck,
    RunService,
    WriteFile,
)
from arrna.testing import App, Fakes


class Offer(BaseModel):
    url: str


def apply(fakes: Fakes | None, *effects: Effect | Absent) -> App:
    def decide() -> Desired:
        return Desired.of(*effects)

    app = App("a", [Gene(name="g", decide=decide)], containers=["c"])
    if fakes:
        app.fakes = fakes
    app.run()
    app.fakes.kube.restart_pod("a")
    return app


VOLUME = PodPart(kind="volume", name="v", value={"emptyDir": {}})

CASES: list[tuple[Effect, bool]] = [
    (Publish(endpoint="e", model=Offer, values={"url": "u"}), True),
    (KubeObject(manifest={"apiVersion": "v1", "kind": "X", "metadata": {"name": "n"}}), True),
    (EnsureOwner(container="c", path="/config", uid=5, gid=6), False),
    (EnsureDir(container="c", path="/config/d", uid=5, gid=6), False),
    (EnsureUser(container="c", name="app", uid=5, gid=6), False),
    (WriteFile(container="c", path="/f", content=SecretStr("x"), uid=5, gid=6), True),
    (RunService(container="c", name="s", command="/s", environment={"A": "1"}), False),
    (ReadyCheck(container="c", name="s", url="http://localhost"), False),
    (VOLUME, True),
    (PodPart(kind="mount", target="c", name="/data", value={"name": "v"}), True),
    (PodPart(kind="container", name="extra", value={"image": "i"}), True),
    (PodPart(kind="init-container", name="extra", value={"image": "i"}), True),
    (
        PodPart(
            kind="container-field", target="c", name="securityContext", value={"privileged": True}
        ),
        True,
    ),
    (PodPart(kind="pod-field", name="securityContext", value={"fsGroup": 5}), True),
    (PodPart(kind="annotation", name="n", value="v"), True),
]


@pytest.mark.parametrize(("effect", "removable"), CASES, ids=lambda v: getattr(v, "key", None))
def test_applies_once_and_undoes(effect: Effect, removable: bool) -> None:
    fakes = Fakes()
    fakes.kube.add_workload("a", "c")
    fakes.files.owners["c", "/config"] = (0, 0)

    apply(fakes, effect)
    writes = fakes.writes
    assert writes > 0

    apply(fakes, effect)
    assert fakes.writes == writes

    if removable:
        apply(fakes, Absent(effect=effect))
        assert fakes.writes == writes + 1
        apply(fakes, Absent(effect=effect))
        assert fakes.writes == writes + 1


def template(app: App) -> dict[str, Any]:
    return app.fakes.kube.objects["StatefulSet", "a"]["spec"]["template"]


def test_pod_parts_leave_everything_else_alone() -> None:
    app = apply(None, VOLUME)
    fakes = app.fakes
    apply(fakes, PodPart(kind="mount", target="c", name="/data", value={"name": "v"}))
    apply(fakes, Absent(effect=VOLUME))

    assert template(app)["spec"] == {
        "containers": [{"name": "c", "volumeMounts": [{"mountPath": "/data", "name": "v"}]}],
        "volumes": [],
        "dnsPolicy": "ClusterFirst",
    }


def test_a_sidecar_goes_after_the_containers_juju_made() -> None:
    """Juju reads its storage from the first container, which must stay its own."""
    app = apply(None, PodPart(kind="container", name="sidecar", value={"image": "i"}))

    assert [c["name"] for c in template(app)["spec"]["containers"]] == ["c", "sidecar"]


def test_an_init_container_runs_before_jujus() -> None:
    """Run first, Juju's charm-init now and then fails on a recreated pod."""
    app = App("a", [], containers=["c"])
    app.run()
    app.fakes.kube.objects["StatefulSet", "a"]["spec"]["template"]["spec"]["initContainers"] = [
        {"name": "charm-init"}
    ]
    apply(app.fakes, PodPart(kind="init-container", name="setup", value={"image": "i"}))

    assert [c["name"] for c in template(app)["spec"]["initContainers"]] == ["setup", "charm-init"]


def test_empty_field_counts_as_removed() -> None:
    part = PodPart(kind="pod-field", name="securityContext", value={"fsGroup": 5})
    fakes = apply(None, part).fakes
    template_spec = fakes.kube.objects["StatefulSet", "a"]["spec"]["template"]["spec"]
    template_spec["securityContext"] = {}
    writes = fakes.writes

    apply(fakes, Absent(effect=part))

    assert fakes.writes == writes


def test_volume_can_change_its_type() -> None:
    fakes = apply(None, VOLUME).fakes
    claim = {"persistentVolumeClaim": {"claimName": "x"}}
    app = apply(fakes, PodPart(kind="volume", name="v", value=claim))

    assert template(app)["spec"]["volumes"] == [{"name": "v", **claim}]


def test_restart_on_restarts_the_service_without_showing_the_value() -> None:
    def service(password: str) -> RunService:
        return RunService(
            container="c", name="s", command="/s", restart_on=(SecretStr(password), 1, None)
        )

    fakes = apply(None, service("one")).fakes
    apply(fakes, service("one"))
    assert fakes.services.restarts == ["s"]

    apply(fakes, service("two"))
    assert fakes.services.restarts == ["s", "s"]
    assert "two" not in str(fakes.services.plans)


def test_stopped_service_is_started() -> None:
    effect = RunService(container="c", name="s", command="/s")
    fakes = apply(None, effect).fakes
    fakes.services.up.clear()

    apply(fakes, effect)

    assert fakes.services.running("c", "s")


def test_user_is_added_to_existing_accounts() -> None:
    fakes = Fakes()
    fakes.kube.add_workload("a", "c")
    fakes.files.content["c", "/etc/passwd"] = "root:x:0:0::/root:/bin/sh\n"
    fakes.files.content["c", "/etc/group"] = "users:x:6:\n"

    apply(fakes, EnsureUser(container="c", name="app", uid=5, gid=6))

    assert fakes.files.content["c", "/etc/passwd"] == (
        "root:x:0:0::/root:/bin/sh\napp:x:5:6::/:/bin/false\n"
    )
    assert fakes.files.content["c", "/etc/group"] == "users:x:6:\n"


def test_kubernetes_writing_a_value_differently_is_not_a_change() -> None:
    manifest = {
        "apiVersion": "v1",
        "kind": "X",
        "metadata": {"name": "n"},
        "spec": {"size": "1024Mi"},
    }
    fakes = apply(None, KubeObject(manifest=manifest)).fakes
    stored = fakes.kube.objects["X", "n"]
    stored["spec"]["size"] = "1Gi"
    fakes.kube.apply = lambda manifest: stored  # type: ignore[method-assign]

    def decide() -> Desired:
        return Desired.of(KubeObject(manifest=manifest))

    app = App("a", [Gene(name="g", decide=decide)])
    app.fakes = fakes

    assert not app.run().changed


def test_publishing_incomplete_data_names_the_field_only() -> None:
    with pytest.raises(TypeError, match="Offer for e: bad url"):
        apply(None, Publish(endpoint="e", model=Offer, values={"wrong": "sensitive"}))


def test_owner_of_a_missing_path_is_a_failure() -> None:
    def decide() -> Desired:
        return Desired.of(EnsureOwner(container="c", path="/nope", uid=1, gid=1))

    report = App("a", [Gene(name="g", decide=decide)], containers=["c"]).run()

    assert report.waiting == ("/nope does not exist",)
