# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Commands into the model for storage's tests, and checks every backend shares.

Kubernetes objects are read with kubectl. The app that mounts the volume is the probe
(`tests/charms/storage-probe`), a pod that only waits, for tests to look in.
"""

import functools
import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import jubilant

CHARM_DIR = Path(__file__).resolve().parents[2]
ROOT = CHARM_DIR.parents[1]
STORAGE = "charmarr-storage"
PROBE = "probe"
PROBE_IMAGE = "ghcr.io/angelnu/pod-gateway:v1.13.0"
NFS_SERVER = Path(__file__).with_name("nfs-server.yaml")
CLAIM = "charmarr-shared-media"
VOLUME = "charmarr-shared-media-pv"
OWNER = {"puid": "1000", "pgid": "1000"}


def storage_active(s: jubilant.Status) -> bool:
    return s.apps[STORAGE].app_status.current == "active"


def settle(juju: jubilant.Juju, ready: Callable[[jubilant.Status], bool] = storage_active) -> None:
    """Apps ready and quiet. On failure, what the agents logged, as CI keeps nothing else."""
    try:
        juju.wait(
            lambda s: ready(s) and jubilant.all_agents_idle(s),
            error=jubilant.any_error,
            timeout=900,
            delay=3,
            successes=3,
        )
    except jubilant.WaitError:
        print(juju.cli("debug-log", "--replay", "--no-tail", "--level", "WARNING"), flush=True)
        raise


def ensure_model(juju: jubilant.Juju) -> None:
    """pytest-jubilant hides add-model's errors, so the model may be missing. Make it, or fail."""
    try:
        juju.cli("show-model", juju.model or "", include_model=False)
    except jubilant.CLIError:
        print(f"Model {juju.model} is missing, making it again", flush=True)
        juju.add_model(juju.model or "")


def deploy_probe(juju: jubilant.Juju) -> None:
    juju.deploy(str(probe()), app=PROBE, trust=True, resources={"probe-image": PROBE_IMAGE})


def start_nfs_server(juju: jubilant.Juju) -> str:
    """An NFS server in the model, as in `nfs-server.yaml`. Its service address."""
    applied = kubectl(juju, "apply", "-f", str(NFS_SERVER))
    assert applied.returncode == 0, applied.stderr
    ready = kubectl(juju, "rollout", "status", "deploy/nfs-server", "--timeout=300s")
    assert ready.returncode == 0, ready.stderr
    service = kube(juju, "get", "service", "nfs-server")
    assert service, "no nfs-server service"
    return service["spec"]["clusterIP"]


def deploy_storage(juju: jubilant.Juju, config: dict[str, str]) -> None:
    juju.deploy(str(packed(CHARM_DIR)), app=STORAGE, trust=True, config=config)
    settle(juju)


def remove_storage(juju: jubilant.Juju) -> None:
    juju.remove_application(STORAGE, force=True)
    juju.wait(lambda s: STORAGE not in s.apps, timeout=300)


def kubectl(juju: jubilant.Juju, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["kubectl", "-n", juju.model or "", *args], capture_output=True, text=True, timeout=330
    )


def kube(juju: jubilant.Juju, *args: str) -> dict[str, Any] | None:
    """The object as JSON, or None if Kubernetes has none."""
    done = kubectl(juju, *args, "-o", "json")
    if "NotFound" in done.stderr:
        return None
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def claim(juju: jubilant.Juju) -> dict[str, Any]:
    found = kube(juju, "get", "pvc", CLAIM)
    assert found, f"no PVC {CLAIM}"
    return found


def volume(juju: jubilant.Juju) -> dict[str, Any]:
    found = kube(juju, "get", "pv", VOLUME)
    assert found, f"no PV {VOLUME}"
    return found


def mounts(juju: jubilant.Juju) -> list[str]:
    """What the probe's container has mounted, from its /proc/mounts."""
    done = kubectl(juju, "exec", f"{PROBE}-0", "-c", PROBE, "--", "cat", "/proc/mounts")
    assert done.returncode == 0, done.stderr
    return [line.split()[1] for line in done.stdout.splitlines() if line]


def published(juju: jubilant.Juju) -> dict[str, Any]:
    """What storage published on media-storage, as the probe sees it."""
    unit = f"{PROBE}/0"
    shown = json.loads(juju.cli("show-unit", unit, "--format=json"))
    for relation in shown[unit].get("relation-info", []):
        if relation.get("endpoint") == "media-storage":
            return json.loads(relation["application-data"]["config"])
    raise AssertionError(f"{unit} sees nothing on media-storage")


def relate(juju: jubilant.Juju) -> None:
    juju.integrate(f"{PROBE}:media-storage", f"{STORAGE}:media-storage")
    settle(juju, jubilant.all_active)


def unrelate(juju: jubilant.Juju) -> None:
    juju.remove_relation(f"{PROBE}:media-storage", f"{STORAGE}:media-storage")
    settle(juju, lambda s: storage_active(s) and not probe_volumes(juju))
    rolled = kubectl(juju, "rollout", "status", f"statefulset/{PROBE}", "--timeout=300s")
    assert rolled.returncode == 0, rolled.stderr


def probe_volumes(juju: jubilant.Juju) -> list[str]:
    """The probe's volumes from storage, as its pod template has them."""
    found = kube(juju, "get", "statefulset", PROBE)
    assert found, f"no statefulset {PROBE}"
    volumes = found["spec"]["template"]["spec"].get("volumes") or []
    return [v["name"] for v in volumes if "persistentVolumeClaim" in v]


def check_published(juju: jubilant.Juju) -> None:
    data = published(juju)
    assert data["pvc_name"] == CLAIM, data
    assert data["mount_path"] == "/data", data
    assert (data["puid"], data["pgid"]) == (1000, 1000), data


def check_standby(juju: jubilant.Juju) -> None:
    """A second unit waits while the leader keeps working."""
    juju.add_unit(STORAGE)

    def two_units(s: jubilant.Status) -> bool:
        units = s.apps[STORAGE].units.values()
        return len(units) == 2 and all(
            u.workload_status.current == "active" for u in units if u.leader
        )

    settle(juju, two_units)
    units = juju.status().apps[STORAGE].units
    others = [u.workload_status.message for u in units.values() if not u.leader]
    assert others and all("Standby" in m for m in others), others


def check_kept_on_remove(juju: jubilant.Juju, kinds: tuple[str, ...]) -> None:
    juju.config(STORAGE, {"cleanup-on-remove": "false"})
    # A standby unit keeps the app waiting, so only quiet agents are waited for.
    settle(juju, lambda _: True)
    remove_storage(juju)
    for kind, name in (("pvc", CLAIM), ("pv", VOLUME)):
        if kind in kinds:
            assert kube(juju, "get", kind, name), f"{kind} {name} went with the charm"


def check_deleted_on_remove(
    juju: jubilant.Juju, config: dict[str, str], kinds: tuple[str, ...]
) -> None:
    deploy_storage(juju, {**config, "cleanup-on-remove": "true"})
    remove_storage(juju)
    for kind, name in (("pvc", CLAIM), ("pv", VOLUME)):
        if kind in kinds:
            assert kube(juju, "get", kind, name) is None, f"{kind} {name} outlived the charm"


def probe() -> Path:
    if built := os.environ.get("TEST_CHARMS_DIR"):
        return next(Path(built).glob("arrna-storage-probe_*.charm"))
    return build(ROOT / "tests/charms/storage-probe")


def packed(charm: Path) -> Path:
    """The charm CI built, or packed here with the shared code it imports."""
    if built := os.environ.get("CHARM_PATH"):
        return Path(built)
    return build(charm)


@functools.cache
def build(charm: Path) -> Path:
    done = subprocess.run(
        [sys.executable, str(ROOT / "tools/build.py"), str(charm)],
        check=True,
        capture_output=True,
        text=True,
    )
    return Path(done.stdout.split()[-1])
