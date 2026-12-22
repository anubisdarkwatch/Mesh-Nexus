"""One isolated Meshtastic BLE or TCP session. No bridge/database ownership here."""
import threading
import time


def run_session(pipe, cfg):
    from delivery import parse_mt_routing_ack
    from network_sentinel import arm_keepalive, tcp_health
    from nexus import mt_ble_health, open_mt, parse_mt_packet
    from pubsub import pub

    tcp = cfg.get("transport") == "tcp"
    health = tcp_health if tcp else mt_ble_health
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
        if interface is not iface or iface is None or lost.is_set():
            return
        parsed = parse_mt_packet(packet, iface)
        if not parsed:
            return
        emit("rf", parsed["rssi"], parsed["snr"])
        emit("rx", parsed["channel"], parsed["sender"], parsed["text"], parsed["key"])

    def routing(packet, interface):
        if interface is not iface or iface is None or lost.is_set():
            return
        ack = parse_mt_routing_ack(packet)
        if ack:
            emit("ack", ack)

    try:
        pub.subscribe(rx, "meshtastic.receive.text")
        pub.subscribe(routing, "meshtastic.receive.routing")
        pub.subscribe(disconnected, "meshtastic.connection.lost")
        iface = open_mt(cfg)
        if tcp:
            arm_keepalive(iface.socket)
        ok, reason = health(iface)
        if not ok:
            raise RuntimeError(reason)
        emit("ready")
        next_check = 0
        while True:
            if lost.is_set():
                emit("lost", "TCP disconnect event" if tcp else "Bluetooth disconnect event")
                break
            if time.monotonic() >= next_check:
                ok, reason = health(iface)
                if not ok:
                    emit("lost", reason)
                    break
                emit("health")
                next_check = time.monotonic() + 5
            if not pipe.poll(0.2):
                continue
            cmd = pipe.recv()
            if cmd[0] == "stop":
                break
            if cmd[0] != "send":
                continue
            ok, reason = health(iface)
            if not ok:
                emit("lost", reason)
                break
            pkt = iface.sendText(cmd[1], channelIndex=cfg["channel"], wantAck=True)
            ok, reason = health(iface)
            if not ok:
                emit("lost", reason)
                break
            pkt_id = getattr(pkt, "id", None)
            emit("sent", int(pkt_id) if pkt_id else None)
    except Exception as e:
        try:
            emit("error", str(e))
        except (OSError, EOFError):
            pass
    finally:
        try:
            pub.unsubscribe(rx, "meshtastic.receive.text")
            pub.unsubscribe(routing, "meshtastic.receive.routing")
            pub.unsubscribe(disconnected, "meshtastic.connection.lost")
        except Exception:
            pass
        if iface is not None:
            try:
                iface.close()
            except Exception:
                pass
        pipe.close()


def dispose_session(proc, pipe, grace=6):
    """Bound cleanup; never start a second session while the first is alive."""
    try:
        if proc.is_alive():
            try:
                pipe.send(("stop",))
            except (OSError, EOFError):
                pass
            proc.join(grace)
        forced = proc.is_alive()
        if forced:
            proc.terminate()
            proc.join(3)
        if proc.is_alive():
            proc.kill()
            proc.join(3)
        if proc.is_alive():
            raise RuntimeError("MT worker could not be stopped; restart Nexus")
        return forced
    finally:
        pipe.close()
        if not proc.is_alive():
            proc.close()
