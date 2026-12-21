"""EXPERIMENT. The same pass as main.rs, with the imports a real ArrNA charm would have."""
import json, os, ssl, sys
import httpx, lightkube, ops, pydantic  # noqa
import lightkube.resources.apps_v1, lightkube.resources.core_v1  # noqa
from concurrent.futures import ThreadPoolExecutor
import hooktools
SA = "/var/run/secrets/kubernetes.io/serviceaccount/"
CTX = ssl.create_default_context(cafile=SA + "ca.crt")
PLAIN = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
def run():
    par = "PAR" in os.environ; app = os.environ["JUJU_UNIT_NAME"].split("/")[0]; model = os.environ["JUJU_MODEL_NAME"]
    c = hooktools.Client()
    def j(cmd, *a):
        out = c.call(cmd, [*a, "--format=json"])[1]; return json.loads(out) if out else None
    leader = j("is-leader"); cfg = j("config-get"); rels = peers = 0
    for e in ("media-storage", "vpn-gateway", "download-client", "media-manager", "media-indexer", "crowsnest", "ingress"):
        for r in j("relation-ids", e):
            rels += 1; p = j("relation-list", "-r", r, "--app")
            for a in (p, app):
                d = j("relation-get", "-r", r, "-", a, "--app") or {}
                if "config" in d: json.loads(d["config"]); peers += 1
    key = j("secret-get", "--label", "api-key", "--refresh")["api-key"]; info = j("secret-info-get", "--label", "api-key")
    base = cfg.get("ingress-path") or f"/{app}"; token = open(SA + "token").read().strip()
    http = httpx.Client(verify=PLAIN, trust_env=False, timeout=3)
    k = httpx.Client(verify=CTX, trust_env=False, timeout=3, headers={"Authorization": f"Bearer {token}"})
    api = f"https://{os.environ['KUBERNETES_SERVICE_HOST']}:{os.environ['KUBERNETES_SERVICE_PORT']}"
    def peb():
        v = []
        for n in ("radarr", "scraparr"):
            u = httpx.Client(transport=httpx.HTTPTransport(uds=f"/charm/containers/{n}/pebble.socket", verify=PLAIN))
            v += [u.get("http://localhost" + p).json() for p in ("/v1/plan?format=yaml", "/v1/services", "/v1/checks")]
            if n == "radarr": xml = u.get("http://localhost/v1/files?action=read&path=/config/config.xml", headers={"Accept": "multipart/form-data"}).text
        return v, xml
    def kub(): return [k.get(api + p).json() for p in (f"/apis/apps/v1/namespaces/{model}/statefulsets/{app}", f"/api/v1/namespaces/{model}/pods/{app}-0")]
    def get(p): return http.get(f"http://localhost:7878{base}/api/v3/{p}", headers={"X-Api-Key": key}).json()
    paths = ("config/host", "downloadclient", "rootfolder", "qualityprofile", "queue")
    if par:
        with ThreadPoolExecutor(7) as ex:
            a, b, cs = ex.submit(peb), ex.submit(kub), [ex.submit(get, p) for p in paths]
            (pv, xml), kv, av = a.result(), b.result(), [x.result() for x in cs]
    else: (pv, xml), kv, av = peb(), kub(), [get(p) for p in paths]
    running = any(s["name"] == "radarr" and s["current"] == "active" for s in pv[1]["result"])
    s, p = kv; fresh = s["status"]["observedGeneration"] >= s["metadata"]["generation"] and s["status"]["updateRevision"] == p["metadata"]["labels"]["controller-revision-hash"]
    c.call("status-set", ["active", ""]); J = json.dumps
    print(f"leader={J(leader)} rels={rels} data={peers} rotate={J(isinstance(info, dict))} key_in_xml={J(key in xml)} running={J(running)} pod_current={J(fresh)} host={J(av[0]['urlBase'])} clients={len(av[1])} roots={len(av[2])} profiles={len(av[3])} queue={av[4]['totalRecords']}")
if __name__ == "__main__": run() if "COLD" in os.environ else ops.main(run)
