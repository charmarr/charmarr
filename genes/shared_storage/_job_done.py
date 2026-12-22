# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Succeeds once a Job has finished, or is gone. A Watch runs it next to the charm.

Arguments: namespace and Job name. Only the standard library, so it starts fast.
"""

import json
import os
import ssl
import sys
import urllib.error
import urllib.request

ACCOUNT = "/var/run/secrets/kubernetes.io/serviceaccount"


def finished(namespace: str, name: str) -> bool:
    host = os.environ.get("KUBERNETES_SERVICE_HOST", "kubernetes.default.svc")
    port = os.environ.get("KUBERNETES_SERVICE_PORT", "443")
    with open(f"{ACCOUNT}/token") as file:
        token = file.read()
    request = urllib.request.Request(
        f"https://{f'[{host}]' if ':' in host else host}:{port}"
        f"/apis/batch/v1/namespaces/{namespace}/jobs/{name}",
        headers={"Authorization": f"Bearer {token}"},
    )
    trust = ssl.create_default_context(cafile=f"{ACCOUNT}/ca.crt")
    try:
        with urllib.request.urlopen(request, context=trust, timeout=2) as response:
            status = json.load(response).get("status") or {}
    except urllib.error.HTTPError as e:
        return e.code == 404
    return bool(status.get("succeeded") or status.get("failed"))


if __name__ == "__main__":
    sys.exit(0 if finished(sys.argv[1], sys.argv[2]) else 1)
