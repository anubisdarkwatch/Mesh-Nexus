"""One isolated Meshtastic BLE or TCP session. No bridge/database ownership here."""
import threading, time


def run_session(pipe, cfg):
    from nexus import open_mt, mt_ble_health
    from pubsub import pub
    from network_sentinel import arm_keepalive, tcp_health
    tcp=cfg.get("transport")=="tcp"
    health=tcp_health if tcp else mt_ble_health
    iface = None
    lost = threading.Event()
    lock = threading.Lock()
    def emit(*event):
        with lock:
            pipe.send(event)
    def disconnected(interface):
        if iface is not None and interface is iface:
            lost.set()
    def rx(packet, interface):
        if interface is not iface or iface is None or lost.is_set(): return
        if packet.get('to') != 0xffffffff and packet.get('toId') != '^all': return
        my_num = getattr(getattr(iface,'myInfo',None),'my_node_num',None)
        if my_num is not None and packet.get('from') == my_num: return
        user = (getattr(iface,'nodesByNum',None) or {}).get(packet.get('from'),{}).get('user',{})
        sender = user.get('longName') or packet.get('fromId') or str(packet.get('from','unknown'))
        emit('rf',packet.get('rxRssi'),packet.get('rxSnr'))
        emit('rx',packet.get('channel',0),sender,packet.get('decoded',{}).get('text'),(packet.get('from'),packet.get('id')))
    try:
        pub.subscribe(rx,'meshtastic.receive.text')
        pub.subscribe(disconnected,'meshtastic.connection.lost')
        iface = open_mt(cfg)
        if tcp: arm_keepalive(iface.socket)
        ok, reason = health(iface)
        if not ok: raise RuntimeError(reason)
        emit('ready')
        next_check = 0
        while True:
            if lost.is_set():
                emit('lost','TCP disconnect event' if tcp else 'Bluetooth disconnect event'); break
            if time.monotonic() >= next_check:
                ok, reason = health(iface)
                if not ok: emit('lost',reason); break
                emit('health'); next_check = time.monotonic()+5
            if not pipe.poll(.2): continue
            cmd = pipe.recv()
            if cmd[0] == 'stop': break
            if cmd[0] != 'send': continue
            ok, reason = health(iface)
            if not ok: emit('lost',reason); break
            iface.sendText(cmd[1],channelIndex=cfg['channel'])
            ok, reason = health(iface)
            if not ok: emit('lost',reason); break
            emit('sent')
    except Exception as e:
        try: emit('error',str(e))
        except (OSError,EOFError): pass
    finally:
        try: pub.unsubscribe(rx,'meshtastic.receive.text'); pub.unsubscribe(disconnected,'meshtastic.connection.lost')
        except Exception: pass
        if iface is not None:
            try: iface.close()
            except Exception: pass
        pipe.close()


def dispose_session(proc, pipe, grace=6):
    """Bound cleanup; never start a second session while the first is alive."""
    try:
        if proc.is_alive():
            try: pipe.send(('stop',))
            except (OSError,EOFError): pass
            proc.join(grace)
        forced = proc.is_alive()
        if forced:
            proc.terminate(); proc.join(3)
        if proc.is_alive():
            proc.kill(); proc.join(3)
        if proc.is_alive(): raise RuntimeError('MT worker could not be stopped; restart Nexus')
        return forced
    finally:
        pipe.close()
        if not proc.is_alive(): proc.close()
