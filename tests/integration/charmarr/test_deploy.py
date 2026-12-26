# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The released stack, deployed through the Terraform module as users do, comes up wired.

Runs after a release: how long the module takes to bring every app to active and idle, then
the same wiring checks as the fresh deploy, as QA of what users get.
"""

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import jubilant
import pytest

from tests.integration.charmarr.helpers import ROOT, WIRING, charm_error, settle, vpn

HARNESS = Path(__file__).with_name("terraform")
TIMEOUT = 1800


def summary(line: str) -> None:
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a") as file:
            file.write(f"{line}\n")


@pytest.fixture(scope="module")
def all_active_in(juju: jubilant.Juju, tmp_path_factory: pytest.TempPathFactory) -> float:
    """Seconds from `terraform apply` until every app is active and every agent idle."""
    work = tmp_path_factory.mktemp("terraform")
    main = (HARNESS / "main.tf").read_text()
    module = str(ROOT / "terraform/charmarr")
    (work / "main.tf").write_text(main.replace("../../../../terraform/charmarr", module))
    key, gluetun = vpn(juju)
    env = os.environ | {
        "TF_VAR_model_uuid": juju.show_model().model_uuid,
        "TF_VAR_channel": os.environ.get("CHARMARR_CHANNEL", "latest/edge"),
        "TF_VAR_wireguard_private_key": key,
        "TF_VAR_cluster_cidrs": gluetun.pop("cluster-cidrs"),
        "TF_VAR_vpn": json.dumps(
            {k.removeprefix("vpn-").replace("-", "_"): v for k, v in gluetun.items()}
        ),
    }
    terraform = shutil.which("terraform") or shutil.which("tofu") or "terraform"
    subprocess.run([terraform, "init", "-input=false"], cwd=work, env=env, check=True)

    start = time.monotonic()
    subprocess.run(
        [terraform, "apply", "-auto-approve", "-input=false"], cwd=work, env=env, check=True
    )
    juju.wait(
        lambda s: jubilant.all_active(s) and jubilant.all_agents_idle(s),
        error=charm_error,
        timeout=TIMEOUT - (time.monotonic() - start),
        delay=5,
    )
    took = round(time.monotonic() - start)
    settle(juju, timeout=600)
    summary(f"ALL ACTIVE IN {took}s")
    print(f"ALL ACTIVE IN {took}s", flush=True)
    return took


def test_qa(juju: jubilant.Juju, all_active_in: float, capsys: pytest.CaptureFixture[str]) -> None:
    failed = []
    for check in WIRING:
        try:
            check(juju)
        except (AssertionError, jubilant.CLIError, ValueError, KeyError) as e:
            failed.append(f"{check.__name__}: {e}")
    assert not failed, "QA failed:\n" + "\n".join(failed)

    line = f"QA OK: {len(WIRING)} checks passed, all active in {all_active_in:.0f}s"
    summary(line)
    with capsys.disabled():
        print(f"\nALL ACTIVE IN {all_active_in:.0f}s\n{line}", flush=True)
