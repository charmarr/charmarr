import subprocess,time,os,statistics,sys
label=sys.argv[1]; U=os.environ["U"]
def spin():
    t=time.perf_counter(); x=0
    for i in range(1500000): x+=i*i
    return (time.perf_counter()-t)*1000
print("== %s: cpu loop %.0f ms"%(label,statistics.median(spin() for _ in range(5))),flush=True)
pre="cd $JUJU_CHARM_DIR; export JUJU_DISPATCH_PATH=hooks/update-status PYTHONPATH=lib:src; "; cl="python3 -I -S /tmp/client.py "
V=[("juju only","true",8),("python today","./dispatch",3),("python today + runtime",cl+"/tmp/w1.sock",6),("lean python, first hook","COLD=1 venv/bin/python src/lean.py",4),("lean python, warm",cl+"/tmp/w2.sock",10),("rust","./arrna-rs",10)]
# time inside the hook with date-free /proc/uptime is too coarse, so print perf time from the shell's own clock
for n,c,k in V:
    tot=[];own=[]
    for i in range(k):
        t=time.perf_counter()
        r=subprocess.run(["juju-exec",U,pre+"a=$(date +%s%N); "+c+" >/dev/null 2>&1; rc=$?; b=$(date +%s%N); echo $rc $(( (b-a)/1000 ))"],capture_output=True,text=True)
        tot.append((time.perf_counter()-t)*1000); rc,us=r.stdout.split(); assert rc=="0",(n,r); own.append(int(us)/1000)
    print("%-26s charm %6.0f ms   whole juju-exec %6.0f ms"%(n,statistics.median(own),statistics.median(tot)),flush=True)
