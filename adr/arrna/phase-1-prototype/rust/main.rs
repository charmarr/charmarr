// EXPERIMENT. One "nothing changed" Radarr pass: read everything, compare, write only status.
use serde_json::Value;
use std::{collections::HashMap, env, fs, io::{Read, Write}, os::unix::net::UnixStream, sync::Arc, thread, time::Duration};

// --- Juju hook tool socket (Go gob over net/rpc)
fn uint(n: u64, o: &mut Vec<u8>) {
    if n < 128 { o.push(n as u8) } else { let b = n.to_be_bytes(); let s = (n.leading_zeros() / 8) as usize; o.push((256 - (8 - s)) as u8); o.extend(&b[s..]) }
}
fn int(n: i64, o: &mut Vec<u8>) { uint(if n < 0 { ((!n as u64) << 1) | 1 } else { (n as u64) << 1 }, o) }
fn st(s: &[u8], o: &mut Vec<u8>) { uint(s.len() as u64, o); o.extend(s) }
fn msg(b: Vec<u8>, o: &mut Vec<u8>) { uint(b.len() as u64, o); o.extend(b) }
fn struct_def(id: i64, name: &str, f: &[(&str, i64)], o: &mut Vec<u8>) {
    let mut b = vec![]; int(-id, &mut b); b.extend([3, 1, 1]); st(name.as_bytes(), &mut b); b.push(1); int(id, &mut b); b.extend([0, 1]); uint(f.len() as u64, &mut b);
    for (n, t) in f { b.push(1); st(n.as_bytes(), &mut b); b.push(1); int(*t, &mut b); b.push(0) }
    b.extend([0, 0]); msg(b, o)
}
struct Rd<'a>(&'a [u8], usize);
impl Rd<'_> {
    fn u(&mut self) -> u64 { let c = self.0[self.1]; self.1 += 1; if c < 128 { return c as u64 } let n = 256 - c as usize; let v = self.0[self.1..self.1 + n].iter().fold(0, |a, x| a << 8 | *x as u64); self.1 += n; v }
    fn n(&mut self) -> i64 { let u = self.u(); if u & 1 == 1 { !((u >> 1) as i64) } else { (u >> 1) as i64 } }
    fn b(&mut self) -> Vec<u8> { let n = self.u() as usize; let v = self.0[self.1..self.1 + n].to_vec(); self.1 += n; v }
}
struct Juju { s: UnixStream, seq: u64, types: HashMap<i64, Vec<(String, i64)>>, ctx: String, dir: String }
impl Juju {
    fn new() -> Self { Juju { s: UnixStream::connect(env::var("JUJU_AGENT_SOCKET_ADDRESS").unwrap()).unwrap(), seq: 0, types: HashMap::new(), ctx: env::var("JUJU_CONTEXT_ID").unwrap(), dir: env::current_dir().unwrap().display().to_string() } }
    fn message(&mut self) -> Vec<u8> {
        let mut c = [0u8; 1]; self.s.read_exact(&mut c).unwrap(); let mut n = c[0] as usize;
        if n >= 128 { let mut l = vec![0; 256 - n]; self.s.read_exact(&mut l).unwrap(); n = l.iter().fold(0, |a, x| a << 8 | *x as usize) }
        let mut b = vec![0; n]; self.s.read_exact(&mut b).unwrap(); b
    }
    fn value(&mut self) -> HashMap<String, (Vec<u8>, i64)> {
        loop {
            let m = self.message(); let mut r = Rd(&m, 0); let t = r.n();
            if t < 0 { r.u(); r.u(); r.u(); r.b(); r.u(); r.n(); r.u(); r.u(); let k = r.u(); let f = (0..k).map(|_| { r.u(); let n = String::from_utf8(r.b()).unwrap(); r.u(); let t = r.n(); r.u(); (n, t) }).collect(); self.types.insert(-t, f); continue }
            let f = &self.types[&t]; let (mut o, mut i) = (HashMap::new(), 0usize);
            loop { let d = r.u() as usize; if d == 0 { return o } i += d; let (n, ft) = &f[i - 1];
                o.insert(n.clone(), match ft { 5 | 6 => (r.b(), 0), 2 => (vec![], r.n()), _ => (vec![], r.u() as i64) }); }
        }
    }
    fn call(&mut self, cmd: &str, args: &[&str]) -> (i64, String) {
        self.seq += 1; let mut o = vec![]; let first = self.seq == 1;
        if first { struct_def(65, "Request", &[("ServiceMethod", 6), ("Seq", 3)], &mut o) }
        let mut b = vec![]; int(65, &mut b); b.push(1); st(b"Jujuc.Main", &mut b); b.push(1); uint(self.seq, &mut b); b.push(0); msg(b, &mut o);
        if first {
            struct_def(66, "Request", &[("ContextId", 6), ("Dir", 6), ("CommandName", 6), ("Args", 67), ("StdinSet", 1), ("Stdin", 5), ("Token", 6)], &mut o);
            let mut b = vec![]; int(-67, &mut b); b.extend([2, 1, 2]); int(67, &mut b); b.extend([0, 1]); int(6, &mut b); b.extend([0, 0]); msg(b, &mut o)
        }
        let mut b = vec![]; int(66, &mut b); for s in [&self.ctx, &self.dir, cmd] { b.push(1); st(s.as_bytes(), &mut b) }
        if !args.is_empty() { b.push(1); uint(args.len() as u64, &mut b); for a in args { st(a.as_bytes(), &mut b) } } b.push(0); msg(b, &mut o);
        self.s.write_all(&o).unwrap(); self.value(); let r = self.value();
        (r.get("Code").map_or(0, |x| x.1), r.get("Stdout").map_or(String::new(), |x| String::from_utf8_lossy(&x.0).into()))
    }
    fn json(&mut self, cmd: &str, args: &[&str]) -> Value { let mut a = args.to_vec(); a.push("--format=json"); serde_json::from_str(&self.call(cmd, &a).1).unwrap_or(Value::Null) }
}
// --- ports
fn pebble(c: &str, path: &str) -> String {
    let mut s = UnixStream::connect(format!("/charm/containers/{c}/pebble.socket")).unwrap();
    write!(s, "GET {path} HTTP/1.0\r\nHost: localhost\r\nAccept: multipart/form-data\r\n\r\n").unwrap(); let mut b = vec![]; s.read_to_end(&mut b).unwrap();
    let t = String::from_utf8_lossy(&b).into_owned(); t.split_once("\r\n\r\n").unwrap().1.to_string()
}
fn kube() -> ureq::Agent {
    let mut roots = rustls::RootCertStore::empty(); let ca = fs::read("/var/run/secrets/kubernetes.io/serviceaccount/ca.crt").unwrap();
    for c in rustls_pemfile::certs(&mut &ca[..]) { roots.add(c.unwrap()).unwrap() }
    let cfg = rustls::ClientConfig::builder_with_provider(Arc::new(rustls::crypto::ring::default_provider())).with_safe_default_protocol_versions().unwrap().with_root_certificates(roots).with_no_client_auth();
    ureq::AgentBuilder::new().tls_config(Arc::new(cfg)).timeout(Duration::from_secs(3)).build()
}
fn main() {
    let par = env::var("PAR").is_ok(); let unit = env::var("JUJU_UNIT_NAME").unwrap(); let app = unit.split('/').next().unwrap().to_string(); let model = env::var("JUJU_MODEL_NAME").unwrap();
    let t0 = std::time::Instant::now(); let mut j = Juju::new();
    let leader = j.json("is-leader", &[]); let cfg = j.json("config-get", &[]); let mut rels = 0; let mut peers = 0;
    for e in ["media-storage", "vpn-gateway", "download-client", "media-manager", "media-indexer", "crowsnest", "ingress"] {
        for r in j.json("relation-ids", &[e]).as_array().unwrap() { let r = r.as_str().unwrap(); rels += 1;
            let l = j.json("relation-list", &["-r", r, "--app"]); let p = l.as_str().unwrap().to_string();
            for a in [&p, &app] { let d = j.json("relation-get", &["-r", r, "-", a, "--app"]); if let Some(s) = d["config"].as_str() { let _: Value = serde_json::from_str(s).unwrap(); peers += 1 } } }
    }
    let key = j.json("secret-get", &["--label", "api-key", "--refresh"])["api-key"].as_str().unwrap().to_string(); let info = j.json("secret-info-get", &["--label", "api-key"]);
    let t1 = t0.elapsed(); let base = cfg["ingress-path"].as_str().filter(|s| !s.is_empty()).map_or(format!("/{app}"), |s| s.to_string());
    let token = fs::read_to_string("/var/run/secrets/kubernetes.io/serviceaccount/token").unwrap(); let http = ureq::AgentBuilder::new().timeout(Duration::from_secs(3)).build();
    let k = kube(); let api = format!("https://{}:{}", env::var("KUBERNETES_SERVICE_HOST").unwrap(), env::var("KUBERNETES_SERVICE_PORT").unwrap());
    let peb = || { let v: Vec<Value> = ["radarr", "scraparr"].iter().flat_map(|c| ["/v1/plan?format=yaml", "/v1/services", "/v1/checks"].map(|p| serde_json::from_str(&pebble(c, p)).unwrap())).collect(); (v, pebble("radarr", "/v1/files?action=read&path=%2Fconfig%2Fconfig.xml")) };
    let kub = || -> Vec<Value> { [format!("/apis/apps/v1/namespaces/{model}/statefulsets/{app}"), format!("/api/v1/namespaces/{model}/pods/{app}-0")].iter().map(|p| k.get(&format!("{api}{p}")).set("Authorization", &format!("Bearer {}", token.trim())).call().unwrap().into_string().map(|s| serde_json::from_str(&s).unwrap()).unwrap()).collect() };
    let get = |p: &str| -> Value { serde_json::from_str(&http.get(&format!("http://localhost:7878{base}/api/v3/{p}")).set("X-Api-Key", &key).call().unwrap().into_string().unwrap()).unwrap() };
    let paths = ["config/host", "downloadclient", "rootfolder", "qualityprofile", "queue"];
    let ((pv, xml), kv, av) = if par {
        thread::scope(|s| { let a = s.spawn(peb); let b = s.spawn(kub); let c: Vec<_> = paths.iter().map(|p| { let get = &get; s.spawn(move || get(p)) }).collect(); (a.join().unwrap(), b.join().unwrap(), c.into_iter().map(|h| h.join().unwrap()).collect::<Vec<_>>()) })
    } else { let a = peb(); let ta = t0.elapsed(); let b = kub(); let tb = t0.elapsed(); let c = paths.iter().map(|p| get(p)).collect(); if env::var("T").is_ok() { eprintln!("juju {t1:?} pebble {:?} kube {:?} app {:?}", ta - t1, tb - ta, t0.elapsed() - tb) } (a, b, c) };
    let running = pv[1]["result"].as_array().unwrap().iter().any(|s| s["name"] == "radarr" && s["current"] == "active");
    let fresh = kv[0]["status"]["observedGeneration"].as_i64() >= kv[0]["metadata"]["generation"].as_i64() && kv[0]["status"]["updateRevision"] == kv[1]["metadata"]["labels"]["controller-revision-hash"];
    j.call("status-set", &["active", ""]);
    println!("leader={leader} rels={rels} data={peers} rotate={} key_in_xml={} running={running} pod_current={fresh} host={} clients={} roots={} profiles={} queue={}", info.is_object(), xml.contains(&key), av[0]["urlBase"], av[1].as_array().unwrap().len(), av[2].as_array().unwrap().len(), av[3].as_array().unwrap().len(), av[4]["totalRecords"]);
}
