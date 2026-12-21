import subprocess,time,os,statistics,sys
e=dict(os.environ,JUJU_DISPATCH_PATH="hooks/update-status");x=[]
for i in range(int(sys.argv[1])):
    t=time.perf_counter(); r=subprocess.run(["./dispatch"],env=e,capture_output=True); x.append((time.perf_counter()-t)*1000)
print("%-34s median %6.0f ms  max %6.0f  rc %d"%(sys.argv[2],statistics.median(x),max(x),r.returncode))
