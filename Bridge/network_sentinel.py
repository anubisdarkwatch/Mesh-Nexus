"""TCP transport monitoring. No extra LoRa packets or second TCP sessions."""
import socket


def arm_keepalive(sock):
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    if hasattr(socket, 'SIO_KEEPALIVE_VALS') and hasattr(sock, 'ioctl'):
        sock.ioctl(socket.SIO_KEEPALIVE_VALS, (1, 5000, 2000))
    else:
        for name, value in [('TCP_KEEPIDLE',5),('TCP_KEEPINTVL',2)]:
            if hasattr(socket,name): sock.setsockopt(socket.IPPROTO_TCP,getattr(socket,name),value)
    for name,value in [('TCP_KEEPCNT',3),('TCP_USER_TIMEOUT',12000)]:
        if hasattr(socket,name):
            try: sock.setsockopt(socket.IPPROTO_TCP,getattr(socket,name),value)
            except OSError: pass


def tcp_health(iface):
    sock=getattr(iface,'socket',None)
    if sock is None: return False,'TCP socket missing'
    try:
        if sock.fileno()<0: return False,'TCP socket closed'
        if sock.getsockopt(socket.SOL_SOCKET,socket.SO_ERROR): return False,'TCP socket error'
        if getattr(iface,'_wantExit',False): return False,'TCP reader stopped'
        connected=getattr(iface,'isConnected',None)
        if connected is not None and not connected.is_set(): return False,'TCP protocol disconnected'
        thread=getattr(iface,'_receiveThread',None)
        if thread is not None and not thread.is_alive(): return False,'TCP reader thread stopped'
        return True,''
    except Exception as e: return False,'TCP health check failed: '+str(e)
