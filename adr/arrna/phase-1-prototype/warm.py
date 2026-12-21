"""PROOF ONLY. Generic: finds the charm class itself by capturing the ops.main call."""
import array, gc, os, runpy, socket, sys
def main():
    path = sys.argv[1]; charm_dir = os.getcwd()
    import ops, hooktools
    os.environ["ARRNA_FAST"] = "3"
    # Run charm.py as __main__ with ops.main captured, so any charm works unchanged.
    got = {}; real = ops.main
    def capture(cls, *a, **k): got["v"] = (cls, a, k)
    ops.main = capture
    sys.argv = [charm_dir + "/src/charm.py"]
    ns = runpy.run_path(sys.argv[0], run_name="__main__"); ops.main = real
    cls, a, k = got["v"]
    hooktools.install()
    try:
        import httpx._config as hc; hc.create_ssl_context()
    except ImportError: pass
    try: os.unlink(path)
    except FileNotFoundError: pass
    s = socket.socket(socket.AF_UNIX); s.bind(path); os.chmod(path, 0o600); s.listen(8)
    gc.collect(); gc.freeze(); print("warm", os.getpid(), cls.__name__, flush=True)
    while True:
        c, _ = s.accept()
        data, anc, _, _ = c.recvmsg(1 << 17, socket.CMSG_SPACE(12))
        fds = array.array("i"); fds.frombytes(anc[0][2][:12]); pid = os.fork()
        if pid == 0:
            code = 1
            try:
                s.close(); os.environ.clear()
                for kv in data.split(b"\0"):
                    if b"=" in kv: n, v = kv.split(b"=", 1); os.environb[n] = v
                for i, f in enumerate(fds): os.dup2(f, i)
                os.chdir(charm_dir)
                try: real(cls, *a, **k); code = 0
                except SystemExit as e: code = e.code if isinstance(e.code, int) else int(bool(e.code))
            except BaseException:
                import traceback; traceback.print_exc()
            finally:
                try: sys.stdout.flush(); sys.stderr.flush()
                except Exception: pass
                os._exit(code)
        for f in fds: os.close(f)
        _, st = os.waitpid(pid, 0); c.sendall(bytes([os.waitstatus_to_exitcode(st) & 255])); c.close()
main()
