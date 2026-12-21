import os,sys,_socket
s=_socket.socket(1,1); s.connect(sys.argv[1])
b=b"\0".join(k+b"="+v for k,v in os.environb.items())+b"\0"
s.sendmsg([b],[(1,1,b"".join(i.to_bytes(4,"little") for i in(0,1,2)))]); r=s.recv(1); os._exit(r[0] if r else 203)
