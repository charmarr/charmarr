"""PROOF ONLY. Talks to Juju's hook tool socket without spawning processes."""
import json, logging, os, socket

def _uint(n):
    if n < 128: return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([256 - len(b)]) + b
def _int(n): return _uint((~n << 1) | 1 if n < 0 else n << 1)
def _b(s):
    s = s.encode() if isinstance(s, str) else s
    return _uint(len(s)) + s
def _msg(b): return _uint(len(b)) + b
_STR, _BOOL, _BYTES, _UINT = 6, 1, 5, 3
def _struct_def(tid, name, fields):
    fs = b"".join(b"\1" + _b(n) + b"\1" + _int(t) + b"\0" for n, t in fields)
    common = b"\1" + _b(name) + b"\1" + _int(tid) + b"\0"
    return _msg(_int(-tid) + b"\3" + b"\1" + common + b"\1" + _uint(len(fields)) + fs + b"\0" + b"\0")
def _slice_def(tid, elem):
    common = b"\2" + _int(tid) + b"\0"
    return _msg(_int(-tid) + b"\2" + b"\1" + common + b"\1" + _int(elem) + b"\0" + b"\0")
_REQ, _BODY, _STRS = 65, 66, 67
_DEFS_REQ = _struct_def(_REQ, "Request", [("ServiceMethod", _STR), ("Seq", _UINT)])
_DEFS_BODY = _struct_def(_BODY, "Request", [("ContextId", _STR), ("Dir", _STR), ("CommandName", _STR),
    ("Args", _STRS), ("StdinSet", _BOOL), ("Stdin", _BYTES), ("Token", _STR)]) + _slice_def(_STRS, _STR)

def _fields(tid, vals):
    out, last = _int(tid), -1
    for i, v in enumerate(vals):
        if v in (None, "", b"", 0, False) or v == []: continue
        out += _uint(i - last); last = i
        if v is True: out += b"\1"
        elif isinstance(v, int): out += _uint(v)
        elif isinstance(v, list): out += _uint(len(v)) + b"".join(_b(x) for x in v)
        else: out += _b(v)
    return _msg(out + b"\0")

class _R:
    def __init__(s, b): s.b, s.i = b, 0
    def u(s):
        c = s.b[s.i]; s.i += 1
        if c < 128: return c
        n = 256 - c; v = int.from_bytes(s.b[s.i:s.i+n], "big"); s.i += n; return v
    def n(s):
        u = s.u(); return ~(u >> 1) if u & 1 else u >> 1
    def bs(s):
        n = s.u(); v = s.b[s.i:s.i+n]; s.i += n; return v

class Client:
    def __init__(self):
        self.seq = 0; self.first = True
        self.s = socket.socket(socket.AF_UNIX); self.s.connect(os.environ["JUJU_AGENT_SOCKET_ADDRESS"])
        self.f = self.s.makefile("rb"); self.types = {}
    def _message(self):
        c = self.f.read(1)
        if not c: raise EOFError
        n = c[0]
        if n >= 128: n = int.from_bytes(self.f.read(256 - n), "big")
        return _R(self.f.read(n))
    def _value(self):
        while True:
            r = self._message(); t = r.n()
            if t < 0:  # type definition: remember field names and types
                assert r.u() == 3; r.u(); d = 0; assert r.u() == 1
                r.bs(); d = r.u(); r.n(); assert r.u() == 0; assert r.u() == 1
                fs = []
                for _ in range(r.u()):
                    r.u(); name = r.bs().decode(); r.u(); ft = r.n(); r.u(); fs.append((name, ft))
                self.types[-t] = fs; continue
            out, i = {}, -1
            while (d := r.u()):
                i += d; name, ft = self.types[t][i]
                out[name] = r.bs() if ft in (_STR, _BYTES) else r.n() if ft == 2 else r.u()
            return out
    def call(self, cmd, args, stdin=None):
        self.seq += 1
        head = (_DEFS_REQ if self.first else b"") + _fields(_REQ, ["Jujuc.Main", self.seq])
        body = (_DEFS_BODY if self.first else b"") + _fields(_BODY, [os.environ["JUJU_CONTEXT_ID"], os.getcwd(), cmd,
            list(args), stdin is not None, stdin, os.environ.get("JUJU_AGENT_TOKEN", "")])
        self.first = False
        self.s.sendall(head + body)
        h = self._value(); r = self._value()
        if h.get("Error"): raise _Rpc(h["Error"].decode())
        return r.get("Code", 0), r.get("Stdout", b""), r.get("Stderr", b"")

def quiet():
    for n in ("httpcore", "httpx"): logging.getLogger(n).setLevel(logging.WARNING)

_READ = {"secret-get", "secret-info-get", "relation-ids", "config-get", "is-leader", "goal-state"}
_TOOLS = _READ | {"juju-log", "relation-get", "relation-set", "relation-list", "relation-model-get", "status-get", "status-set",
    "secret-add", "secret-set", "secret-remove", "secret-grant", "secret-revoke", "secret-ids", "state-get", "state-set", "state-delete",
    "network-get", "opened-ports", "open-port", "close-port", "application-version-set", "credential-get", "resource-get", "storage-get", "storage-list"}

class _Rpc(Exception): "Juju answered with a protocol level error"

def direct():
    """Hook tool calls skip the process spawn. Hooks in at subprocess.run, so it does not depend on the ops version."""
    import subprocess
    real = subprocess.run; st = {"c": None, "off": False}; cache = {}
    def run(args, *rest, **k):
        name = os.path.basename(str(args[0])) if isinstance(args, (list, tuple)) and args else ""
        if rest or st["off"] or name not in _TOOLS or k.get("shell") or k.get("env") or k.get("cwd") or not os.environ.get("JUJU_CONTEXT_ID"):
            return real(args, *rest, **k)
        rest_args = [str(x) for x in args[1:]]; key = (name, *rest_args); inp = k.get("input")
        text = bool(k.get("text") or k.get("encoding") or k.get("universal_newlines"))
        if name.startswith("secret-") and (name not in _READ or ("--refresh" in rest_args and key not in cache)): cache.clear()
        hit = cache.get(key)
        if hit is None:
            try:
                if st["c"] is None: st["c"] = Client()
                payload = inp.encode() if isinstance(inp, str) else inp
                hit = st["c"].call(name, rest_args, payload)
            except (OSError, EOFError, AssertionError, KeyError, IndexError, _Rpc):
                # Unknown protocol: from here on use the real commands, as stock ops does.
                st["off"] = True; print("arrna: direct socket off", flush=True)
                return real(args, *rest, **k)
            if name in _READ and hit[0] == 0: cache[key] = hit
        code, out, err = hit; cap = k.get("capture_output")
        o = out.decode() if text else out; e = err.decode() if text else err
        r = subprocess.CompletedProcess(args, code, o if cap or k.get("stdout") is not None else None, e if cap or k.get("stderr") is not None else None)
        if k.get("check") and code: raise subprocess.CalledProcessError(code, args, r.stdout, r.stderr)
        return r
    subprocess.run = run

def install():
    if not int(os.environ.get("ARRNA_FAST", "0")): return
    quiet(); direct()
    try:
        import functools, httpx._config as hc, httpx._transports.default as td
        f = functools.lru_cache(hc.create_ssl_context); hc.create_ssl_context = f; td.create_ssl_context = f
    except ImportError: pass
