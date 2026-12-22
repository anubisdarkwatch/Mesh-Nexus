import argparse
import asyncio
import importlib.metadata
import ipaddress
import json
import os
import platform
import queue
import re
import secrets
import sqlite3
import threading
import time
import webbrowser
from collections import deque
from contextlib import asynccontextmanager, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from delivery import DeliveryTracker, MC_PUBLIC_PSK, coerce_psk, parse_mt_routing_ack
from lan_auth import LAN_LOGIN_HTML, LanAuth, allowed_host, lan_ipv4_addresses
from nexus_go_serial import MultiSlaveAggregator, build_command

ROOT = Path(__file__).resolve().parent
VERSION = "0.4.5-beta.1"
MARK = "[NEXUS "
MT_HEALTH_INTERVAL = 5.0

# One discovery/connection handshake at a time on the host BLE adapter.
BLE_GATE = threading.Lock()


def mt_ble_health(iface):
    """Check the actual Bleak transport, not time since the last mesh message."""
    wrapper = getattr(iface, "client", None)
    if wrapper is None:
        return False, "BLE client closed"
    client = getattr(wrapper, "bleak_client", None)
    if client is None:
        return False, "BLE transport health unavailable"
    try:
        connected = client.is_connected
        if not isinstance(connected, bool):
            return False, "Unsupported BLE health API"
        if not connected:
            return False, "Bluetooth link disconnected"
        if getattr(iface, "_want_receive", True) is False:
            return False, "BLE receive loop stopped"
        thread = getattr(iface, "_receiveThread", None)
        if thread is not None and not thread.is_alive():
            return False, "BLE receive thread stopped"
        return True, ""
    except Exception as e:
        return False, "Bluetooth health check failed: " + str(e)


def parse_mt_packet(packet, iface):
    """Extract broadcast text payload and RF metrics from a Meshtastic packet."""
    if packet.get("to") != 0xFFFFFFFF and packet.get("toId") != "^all":
        return None
    my_num = getattr(getattr(iface, "myInfo", None), "my_node_num", None)
    if my_num is not None and packet.get("from") == my_num:
        return None
    user = (getattr(iface, "nodesByNum", None) or {}).get(packet.get("from"), {}).get("user", {})
    sender = user.get("longName") or packet.get("fromId") or str(packet.get("from", "unknown"))
    return {
        "channel": packet.get("channel", 0),
        "sender": sender,
        "text": packet.get("decoded", {}).get("text"),
        "key": (packet.get("from"), packet.get("id")),
        "rssi": packet.get("rxRssi"),
        "snr": packet.get("rxSnr"),
    }


@contextmanager
def ble_slot():
    with BLE_GATE:
        yield


@asynccontextmanager
async def async_ble_slot():
    while not BLE_GATE.acquire(blocking=False):
        await asyncio.sleep(0.2)
    try:
        yield
    finally:
        BLE_GATE.release()


def retry_delay(failures):
    return min(30, 5 * 2 ** min(3, max(0, failures - 1)))


def fit(s, limit=140):
    b = s.encode("utf-8")
    return s if len(b) <= limit else b[: limit - 3].decode("utf-8", "ignore") + "..."


def network_endpoint(raw, protocol):
    raw_host = raw.get("host", "")
    if raw_host is None:
        raw_host = ""
    if not isinstance(raw_host, str):
        raise ValueError("Enter an IPv4 address or hostname, not a URL")
    host = raw_host.strip().lower()
    port = raw.get("tcp_port", 4403 if protocol == "MT" else 5000)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("TCP port must be 1–65535")
    try:
        ipaddress.IPv4Address(host)
    except ValueError:
        hostname_re = r"(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*"
        if not re.fullmatch(hostname_re, host):
            raise ValueError("Enter an IPv4 address or hostname, not a URL")
    return host, port


def validate_settings(d, old):
    if not isinstance(d, dict):
        raise ValueError("Invalid settings payload")
    new = {}
    for p in ("MT", "MC"):
        raw = d.get(p)
        if not isinstance(raw, dict) or "channel" not in raw:
            raise ValueError("Invalid transport or channel (0–7)")
        mode = raw.get("transport") or "usb"
        port_raw = raw.get("port")
        addr_raw = raw.get("address")
        host_raw = raw.get("host")
        port = (port_raw if isinstance(port_raw, str) else "").strip().upper()
        address = (addr_raw if isinstance(addr_raw, str) else "").strip()
        host = (host_raw if isinstance(host_raw, str) else "").strip()
        ch = raw["channel"]
        if mode not in ("usb", "ble", "tcp") or type(ch) is not int or not 0 <= ch <= 7:
            raise ValueError("Invalid transport or channel (0–7)")
        if mode == "usb" and not re.fullmatch(r"COM[1-9][0-9]{0,3}", port):
            raise ValueError("Invalid COM port")
        if mode == "ble" and not re.fullmatch(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}", address):
            raise ValueError("Select a Windows BLE address from the scan")
        new[p] = {
            "port": port,
            "channel": ch,
            "transport": mode,
            "address": address.upper(),
            "host": host,
            "tcp_port": raw.get("tcp_port", 4403 if p == "MT" else 5000),
        }
        if mode == "tcp":
            new[p]["host"], new[p]["tcp_port"] = network_endpoint(raw, p)

    a, b = new["MT"], new["MC"]

    def identity(c):
        if c["transport"] == "usb":
            return (c["transport"], c["port"])
        if c["transport"] == "ble":
            return (c["transport"], c["address"])
        return (c["transport"], (c["host"], c["tcp_port"]))

    if identity(a) == identity(b):
        raise ValueError("Choose two different radios")
    new["relay_interval_seconds"] = old["relay_interval_seconds"]
    return new


async def scan_ble():
    from bleak import BleakScanner

    devices = await BleakScanner.discover(timeout=15, return_adv=True)
    return sorted(
        [
            {
                "name": adv.local_name or dev.name or "Unnamed BLE device",
                "address": dev.address,
                "rssi": adv.rssi,
                "services": list(adv.service_uuids),
            }
            for dev, adv in devices.values()
        ],
        key=lambda x: x["rssi"],
        reverse=True,
    )


def open_mt(cfg):
    transport = cfg.get("transport", "usb")
    if transport == "tcp":
        from meshtastic.tcp_interface import TCPInterface

        return TCPInterface(hostname=cfg["host"], portNumber=cfg["tcp_port"])
    if transport == "ble":
        from meshtastic.ble_interface import BLEInterface

        return BLEInterface(address=cfg["address"])
    from meshtastic.serial_interface import SerialInterface

    return SerialInterface(devPath=cfg["port"])


async def open_mc(cfg):
    from meshcore import MeshCore

    transport = cfg.get("transport", "usb")
    if transport == "tcp":
        return await MeshCore.create_tcp(cfg["host"], cfg["tcp_port"])
    if transport == "ble":
        # OS pairing is preferred; optional PIN supplied through local environment, never dashboard or logs.
        pin = os.environ.get("NEXUS_MC_PIN")
        return await MeshCore.create_ble(address=cfg["address"], **({"pin": pin} if pin else {}))
    return await MeshCore.create_serial(cfg["port"])


class Nexus:
    def __init__(self, cfg, sim=False, lan=False, rf_verifier_port=""):
        self.cfg = cfg
        self.sim = sim
        self.lan = lan
        self.enabled = False
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self._threads = []
        self._closed = False

        self.reconnect = {p: threading.Event() for p in ("MT", "MC")}
        self.attempts = {p: 0 for p in ("MT", "MC")}
        self.events = deque(maxlen=300)
        self.event_seq = 0
        self.inbox = queue.Queue(maxsize=200)
        self.out = {p: queue.Queue(maxsize=20) for p in ("MT", "MC")}
        self.status = {p: "Simulator" if sim else "Connecting" for p in ("MT", "MC")}
        self.count = {"MT → MC": 0, "MC → MT": 0, "Blocked": 0, "Sent": 0}
        self.seen = {}
        self.last = 0
        self.epoch = 0
        self.started = time.monotonic()
        self.nodes = {}
        self.rxcount = {"MT": 0, "MC": 0}
        self.retry = {p: 0 for p in ("MT", "MC")}
        self.errors = {p: "" for p in ("MT", "MC")}
        self.activity = {p: {"RX": 0, "TX": 0} for p in ("MT", "MC")}
        self.traffic = deque(maxlen=3600)
        self.rf = {p: {} for p in ("MT", "MC")}
        self.mc_health_at = None
        self.mt_health_at = None
        self.mt_disconnects = 0
        self.mt_recoveries = 0
        self.mt_needs_recovery = False
        self.deliveries = DeliveryTracker()
        self.mc_channel_secret = None
        self.mc_echo_ready = False
        self.rf_verifier_port = str(rf_verifier_port or "").strip()
        self.rf_verifier_status = "Connecting" if self.rf_verifier_port else "Disabled"
        self.rf_verifier_error = ""
        self.rf_verifier_wake = threading.Event()
        self.rf_aggregator = MultiSlaveAggregator()

        db_path = ":memory:" if sim else str(ROOT / "history.sqlite3")
        self.db = sqlite3.connect(db_path, check_same_thread=False)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, time TEXT, kind TEXT, text TEXT)"
        )
        self.db.commit()

    def close(self, timeout=3.0):
        """Signal workers to stop, wait briefly for clean teardown, and close SQLite."""
        self.stop.set()
        deadline = time.monotonic() + timeout
        for thread in list(self._threads):
            remaining = max(0.0, deadline - time.monotonic())
            if thread.is_alive():
                thread.join(remaining)
        with self.lock:
            if not self._closed:
                self._closed = True
                try:
                    self.db.close()
                except sqlite3.Error:
                    pass

    def mt_link_lost(self, reason):
        with self.lock:
            if self.status["MT"] == "Connected":
                self.mt_disconnects += 1
                self.mt_needs_recovery = True
            self.errors["MT"] = reason
            self.state("MT", "Disconnected")
            dropped = 0
            while True:
                try:
                    self.out["MT"].get_nowait()
                    dropped += 1
                except queue.Empty:
                    break
            if dropped:
                self.log("DROP", f"MT link lost; discarded {dropped} queued transmission(s)")

    def check_mt_ble(self, iface, lost):
        ok, reason = (
            mt_ble_health(iface) if not lost.is_set() else (False, "Bluetooth disconnect event")
        )
        with self.lock:
            if ok:
                self.mt_health_at = time.strftime("%Y-%m-%d %H:%M:%S")
            else:
                self.mt_link_lost(reason)
                lost.set()
        return ok

    def record_rf(self, p, rssi=None, snr=None):
        with self.lock:
            values = {
                k: v
                for k, v in [("rssi", rssi), ("snr", snr)]
                if type(v) in (int, float) and abs(v) < 1000
            }
            if values:
                self.rf[p] = dict(values, time=time.strftime("%H:%M:%S"))

    def log(self, kind, text, tx_id=None):
        with self.lock:
            row = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "kind": kind, "text": str(text)}
            if tx_id is not None:
                row["tx_id"] = tx_id
            self.events.append(row)
            self.event_seq += 1
            if kind.endswith((" RX", " TX")):
                p, direction = kind.split()
                now = time.monotonic()
                self.activity[p][direction] = now
                self.traffic.append((now, p, direction))
                if not self._closed:
                    try:
                        self.db.execute(
                            "INSERT INTO events(time,kind,text) VALUES (?,?,?)",
                            (row["time"], row["kind"], row["text"]),
                        )
                        self.db.commit()
                    except sqlite3.Error as e:
                        print("History error:", e, flush=True)
        print(kind, text, flush=True)

    def state(self, p, s):
        with self.lock:
            if self.status[p] != s:
                self.status[p] = s
                self.log(p, s)

    def connection(self, p):
        with self.lock:
            self.retry[p] = 0
            self.attempts[p] += 1
            self.state(p, "Connecting")

    def retrying(self, p):
        with self.lock:
            self.retry[p] = time.monotonic() + retry_delay(self.attempts[p])
            self.state(p, "Reconnecting")

    def connected(self, p):
        with self.lock:
            self.attempts[p] = 0
            self.errors[p] = ""
            self.retry[p] = 0
            self.state(p, "Connected")
            if p == "MT" and self.mt_needs_recovery:
                self.mt_recoveries += 1
                self.mt_needs_recovery = False

    def request_reconnect(self, p):
        if p not in self.reconnect:
            raise ValueError("Invalid radio")
        with self.lock:
            if self.sim:
                raise ValueError("Not available in simulator")
            if self.enabled:
                raise ValueError("Pause forwarding first")
            self.reconnect[p].set()
            self.state(p, "Reconnect requested")
            self.log("SYSTEM", p + " reconnect requested; waiting for current operation to finish")

    def wait_retry(self, p):
        while (
            not self.stop.is_set()
            and not self.reconnect[p].is_set()
            and time.monotonic() < self.retry[p]
        ):
            self.stop.wait(0.2)

    async def async_wait_retry(self, p):
        while (
            not self.stop.is_set()
            and not self.reconnect[p].is_set()
            and time.monotonic() < self.retry[p]
        ):
            await asyncio.sleep(0.2)

    def connection_error(self, p, e):
        with self.lock:
            self.errors[p] = str(e)
            self.log("ERROR", p + ": " + str(e))

    def telemetry(self):
        now = time.monotonic()
        bins = {p: [0] * 12 for p in self.out}
        for t, p, _ in self.traffic:
            age = int((now - t) // 5)
            if 0 <= age < 12:
                bins[p][11 - age] += 1
        return {
            "retry": {p: max(0, int(v - now + 0.999)) for p, v in self.retry.items()},
            "errors": dict(self.errors),
            "attempts": dict(self.attempts),
            "activity": {
                p: {d: bool(t and now - t < 3) for d, t in a.items()}
                for p, a in self.activity.items()
            },
            "traffic": bins,
            "rf": dict(self.rf),
            "mc_health_at": self.mc_health_at,
            "mt_health_at": self.mt_health_at,
            "mt_disconnects": self.mt_disconnects,
            "mt_recoveries": self.mt_recoveries,
        }

    def snapshot(self):
        with self.lock:
            if self.deliveries.expire():
                self.event_seq += 1
            deliveries, delivery_counts = self.deliveries.snapshot()
            return {
                "status": dict(self.status),
                "count": dict(self.count),
                "events": list(self.events),
                "event_seq": self.event_seq,
                "enabled": self.enabled,
                "sim": self.sim,
                "lan": self.lan,
                "config": self.cfg,
                "nodes": list(self.nodes.values()),
                "rx": dict(self.rxcount),
                "queued": sum(q.qsize() for q in self.out.values()),
                "uptime": int(time.monotonic() - self.started),
                "deliveries": deliveries,
                "delivery_counts": delivery_counts,
                "mc_echo_ready": self.mc_echo_ready,
                "rf_verifier": self.rf_verifier_info(),
                **self.telemetry(),
            }

    def rf_verifier_info(self):
        with self.lock:
            port = self.rf_verifier_port
            slaves = self.rf_aggregator.summary()["slaves"]
            st = slaves.get(port, {}) if port else {}
            return {
                "port": port,
                "status": self.rf_verifier_status,
                "error": self.rf_verifier_error,
                "board": st.get("board", ""),
                "profile": st.get("profile", ""),
                "rx_count": st.get("rx_count", 0),
                "last_rssi": st.get("last_rssi"),
                "last_snr": st.get("last_snr"),
            }

    def set_rf_verifier(self, port):
        raw = str(port or "").strip()
        if raw and not re.fullmatch(r"(?:COM[1-9][0-9]{0,3}|/dev/[A-Za-z0-9._/-]+)", raw, re.I):
            raise ValueError("Enter a valid serial port (e.g. COM7 or /dev/ttyACM0)")
        if raw.upper().startswith("COM"):
            raw = raw.upper()
        with self.lock:
            if raw and not self.sim:
                for p in ("MT", "MC"):
                    if self.cfg[p].get("transport", "usb") == "usb" and self.cfg[p].get("port", "").upper() == raw.upper():
                        raise ValueError(f"RF verifier must use a separate port from {p}")
            self.rf_verifier_port = raw
            self.rf_verifier_error = ""
            self.rf_verifier_status = "Connecting" if raw else "Disabled"
            self.rf_verifier_wake.set()
            self.log(
                "SYSTEM",
                f"RF verifier set to {raw}" if raw else "RF verifier detached",
            )

    def on_rf_verifier_line(self, port, line):
        parsed = self.rf_aggregator.ingest_line(port, line)
        if not parsed or parsed.get("event") != "rx":
            return None
        with self.lock:
            rec, first = self.deliveries.handle_rf_verifier(
                parsed, mc_psk=self.mc_channel_secret
            )
            if not rec:
                return None
            self.event_seq += 1
            if first:
                self.log("RF VERIFY", f"#{rec['tx_id']} {rec['detail']}")
            return rec

    def rf_verifier_worker(self):
        while not self.stop.is_set():
            self.rf_verifier_wake.clear()
            with self.lock:
                port = self.rf_verifier_port
                if not port:
                    self.rf_verifier_status = "Disabled"
            if not port:
                self.rf_verifier_wake.wait(0.5)
                continue
            ser = None
            try:
                import serial

                with self.lock:
                    self.rf_verifier_status = "Connecting"
                    self.rf_verifier_error = ""
                ser = serial.Serial(port, 115200, timeout=0.4)
                try:
                    ser.write(build_command("json", on=True))
                    ser.write(build_command("state"))
                except Exception:
                    pass
                with self.lock:
                    self.rf_verifier_status = "Connected"
                    self.log("SYSTEM", f"RF verifier connected on {port}")
                while not self.stop.is_set() and not self.rf_verifier_wake.is_set():
                    raw = ser.readline()
                    if not raw:
                        continue
                    line = raw.decode("utf-8", errors="ignore").strip()
                    if line:
                        self.on_rf_verifier_line(port, line)
            except Exception as e:
                with self.lock:
                    if self.rf_verifier_port == port:
                        self.rf_verifier_status = "Reconnecting"
                        self.rf_verifier_error = str(e)
                        self.log("ERROR", f"RF verifier ({port}): {e}")
                for _ in range(25):
                    if self.stop.is_set() or self.rf_verifier_wake.is_set():
                        break
                    self.stop.wait(0.2)
            finally:
                if ser is not None:
                    try:
                        ser.close()
                    except Exception:
                        pass

    def receive(self, p, ch, sender, text, key=None):
        if not isinstance(text, str) or not text.strip():
            return
        try:
            self.inbox.put_nowait((p, ch, sender, text, key))
        except queue.Full:
            self.log("DROP", "Input queue full")

    def toggle(self, on):
        with self.lock:
            self.enabled = on
            self.epoch += 1
            self.log("SYSTEM", "Forwarding " + ("enabled" if on else "paused"))

    def enqueue(self, p, text, route=None):
        with self.lock:
            if self.status[p] not in ("Connected", "Simulator"):
                self.log("DROP", p + " not connected")
                return False
            try:
                self.out[p].put_nowait((text, route, self.epoch, time.monotonic()))
                return True
            except queue.Full:
                self.log("DROP", p + " queue full")
                return False

    def process(self, p, ch, sender, text, key=None):
        with self.lock:
            self.rxcount[p] += 1
            self.nodes[(p, str(sender))] = {
                "network": p,
                "name": str(sender),
                "channel": ch,
                "last": time.strftime("%H:%M:%S"),
            }
            if len(self.nodes) > 500:
                self.nodes.pop(next(iter(self.nodes)))
        if ch != self.cfg[p]["channel"]:
            self.log("FILTER", f'{p} RX on channel {ch}; configured channel {self.cfg[p]["channel"]}')
            return
        with self.lock:
            self.log(p + " RX", f"{sender}: {text}")
            now = time.monotonic()
            self.seen = {k: v for k, v in self.seen.items() if now - v < 300}
            k = (p, key) if key is not None else (p, sender, text)
            if MARK in text or k in self.seen:
                self.count["Blocked"] += 1
                self.log("BLOCK", "Relay marker or duplicate")
                return
            self.seen[k] = now
            if not self.enabled:
                return
            if now - self.last < self.cfg["relay_interval_seconds"]:
                self.count["Blocked"] += 1
                self.log("BLOCK", "Rate limit; message not forwarded")
                return
            dest = "MC" if p == "MT" else "MT"
            route = p + " → " + dest
            if self.enqueue(dest, fit(f"{MARK}{p}] {fit(str(sender), 32)}: {text}"), route):
                self.last = now

    def valid(self, item):
        _, route, epoch, created = item
        with self.lock:
            return time.monotonic() - created < 60 and (
                not route or (self.enabled and self.epoch == epoch)
            )

    def sent(self, p, item, packet_id=None):
        with self.lock:
            self.count["Sent"] += 1
            if item[1]:
                self.count[item[1]] += 1
            tx_id = self.deliveries.register(
                p,
                item[0],
                packet_id=packet_id,
                channel=self.cfg[p].get("channel"),
                simulated=self.sim,
            )
            self.log(p + " TX", item[0] + " (submitted; delivery unconfirmed)", tx_id=tx_id)
            return tx_id

    def on_mt_routing(self, ack_info):
        if not ack_info:
            return
        with self.lock:
            rec, changed = self.deliveries.handle_mt_routing(ack_info)
            if not changed or not rec:
                return
            self.event_seq += 1
            kind = "MT ACK" if rec["status"] == "confirmed" else "MT NAK"
            self.log(kind, f"#{rec['tx_id']} {rec['detail']}")

    def on_mc_rx_log(self, payload):
        with self.lock:
            rec, first_confirm = self.deliveries.handle_mc_rx_log(payload, self.mc_channel_secret)
            if not rec:
                return
            self.event_seq += 1
            if first_confirm:
                self.log("MC ACK", f"#{rec['tx_id']} {rec['detail']}")

    def router(self):
        while not self.stop.is_set():
            try:
                self.process(*self.inbox.get(timeout=0.3))
            except queue.Empty:
                pass
            except Exception as e:
                self.log("ERROR", str(e))

    def simulate(self):
        while not self.stop.wait(0.2):
            for p, q in self.out.items():
                try:
                    item = q.get_nowait()
                except queue.Empty:
                    continue
                if self.valid(item):
                    self.sent(p, item)
                else:
                    self.log("DROP", "Expired or paused relay")

    def mt_ble_worker(self):
        import multiprocessing as mp
        from mt_session import dispose_session, run_session

        ctx = mp.get_context("spawn")
        ble = self.cfg["MT"].get("transport") == "ble"
        transport = "Bluetooth" if ble else "TCP"
        while not self.stop.is_set():
            self.reconnect["MT"].clear()
            proc = None
            pipe = None
            child = None
            gate = False
            ready = False
            pending = None
            try:
                self.connection("MT")
                if ble:
                    self.state("MT", "Waiting for Bluetooth adapter")
                    while not self.stop.is_set() and not self.reconnect["MT"].is_set():
                        if BLE_GATE.acquire(timeout=0.2):
                            gate = True
                            break
                    if not gate or self.stop.is_set() or self.reconnect["MT"].is_set():
                        continue
                self.state("MT", "Connecting")
                pipe, child = ctx.Pipe()
                proc = ctx.Process(target=run_session, args=(child, self.cfg["MT"]), daemon=True)
                proc.start()
                child.close()
                child = None
                deadline = time.monotonic() + (90 if ble else 45)
                next_send = 0
                health_deadline = 0
                send_deadline = 0
                while not self.stop.is_set() and not self.reconnect["MT"].is_set():
                    if pipe.poll(0.2):
                        event = pipe.recv()
                        kind = event[0]
                        if kind == "ready":
                            ready = True
                            health_deadline = time.monotonic() + 20
                            if gate:
                                BLE_GATE.release()
                                gate = False
                            self.connected("MT")
                        elif kind == "health":
                            health_deadline = time.monotonic() + 20
                            with self.lock:
                                self.mt_health_at = time.strftime("%Y-%m-%d %H:%M:%S")
                        elif kind == "rx" and ready:
                            self.receive("MT", *event[1:])
                        elif kind == "rf" and ready:
                            self.record_rf("MT", *event[1:])
                        elif kind == "ack" and ready:
                            self.on_mt_routing(event[1])
                        elif kind == "sent" and pending is not None:
                            pkt_id = event[1] if len(event) > 1 else None
                            self.sent("MT", pending, packet_id=pkt_id)
                            pending = None
                            next_send = time.monotonic() + 2
                        elif kind in ("lost", "error"):
                            raise RuntimeError(event[1])
                    now = time.monotonic()
                    if not proc.is_alive():
                        raise RuntimeError(f"MT {transport} worker exited")
                    if not ready:
                        if now >= deadline:
                            raise TimeoutError(f"MT {transport} connection timed out")
                        continue
                    if pending is not None:
                        if now >= send_deadline:
                            raise TimeoutError("MT send timed out; delivery uncertain")
                        continue
                    if now >= health_deadline:
                        raise TimeoutError(f"MT {transport} watchdog stopped responding")
                    if now < next_send:
                        continue
                    try:
                        item = self.out["MT"].get_nowait()
                    except queue.Empty:
                        continue
                    if not self.valid(item):
                        self.log("DROP", "Expired or paused relay")
                        continue
                    pending = item
                    send_deadline = now + 25
                    pipe.send(("send", item[0]))
            except Exception as e:
                self.connection_error("MT", e)
                if ready:
                    self.mt_link_lost(str(e))
            finally:
                if ready and self.status["MT"] == "Connected":
                    self.mt_link_lost("MT session ended")
                self.state("MT", "Disconnected")
                if pending is not None:
                    self.log("DROP", "MT transmission interrupted; delivery uncertain; not replayed")
                try:
                    if child is not None:
                        child.close()
                    if proc is not None and proc.pid is not None:
                        self.state("MT", f"Closing {transport} session")
                        if dispose_session(proc, pipe):
                            self.log(
                                "SYSTEM",
                                f"MT stalled {transport} session terminated; starting fresh on next attempt",
                            )
                    elif pipe is not None:
                        pipe.close()
                finally:
                    if gate:
                        BLE_GATE.release()
            self.retrying("MT")
            self.wait_retry("MT")

    def mt_worker(self):
        if self.cfg["MT"].get("transport") in ("ble", "tcp"):
            return self.mt_ble_worker()
        from pubsub import pub

        while not self.stop.is_set():
            self.reconnect["MT"].clear()
            iface = None
            lost = threading.Event()

            def disconnected(interface):
                if interface is iface and iface is not None:
                    lost.set()

            def rx(packet, interface):
                if interface is not iface or not iface:
                    return
                parsed = parse_mt_packet(packet, iface)
                if not parsed:
                    return
                self.record_rf("MT", parsed["rssi"], parsed["snr"])
                self.receive("MT", parsed["channel"], parsed["sender"], parsed["text"], parsed["key"])

            def routing(packet, interface):
                if interface is not iface or not iface:
                    return
                ack = parse_mt_routing_ack(packet)
                if ack:
                    self.on_mt_routing(ack)

            pub.subscribe(rx, "meshtastic.receive.text")
            pub.subscribe(routing, "meshtastic.receive.routing")
            pub.subscribe(disconnected, "meshtastic.connection.lost")
            try:
                self.connection("MT")
                iface = open_mt(self.cfg["MT"])
                if not self.reconnect["MT"].is_set():
                    self.connected("MT")
                while (
                    not self.stop.is_set()
                    and not lost.is_set()
                    and not self.reconnect["MT"].is_set()
                ):
                    try:
                        item = self.out["MT"].get(timeout=0.3)
                    except queue.Empty:
                        continue
                    if not self.valid(item):
                        self.log("DROP", "Expired or paused relay")
                        continue
                    try:
                        pkt = iface.sendText(
                            item[0], channelIndex=self.cfg["MT"]["channel"], wantAck=True
                        )
                        pkt_id = getattr(pkt, "id", None)
                        self.sent("MT", item, packet_id=int(pkt_id) if pkt_id else None)
                    except Exception as e:
                        self.log("ERROR", "MT send failed: " + str(e))
                        raise
                    self.stop.wait(2)
            except Exception as e:
                self.connection_error("MT", e)
            finally:
                self.state("MT", "Disconnected")
                pub.unsubscribe(rx, "meshtastic.receive.text")
                pub.unsubscribe(routing, "meshtastic.receive.routing")
                pub.unsubscribe(disconnected, "meshtastic.connection.lost")
                if iface:
                    try:
                        iface.close()
                    except Exception:
                        pass
            self.retrying("MT")
            self.wait_retry("MT")

    async def mc_worker(self):
        from meshcore import EventType

        while not self.stop.is_set():
            self.reconnect["MC"].clear()
            mc = None
            lost = asyncio.Event()

            async def rx(event):
                d = event.payload or {}
                self.record_rf("MC", d.get("rssi"), d.get("snr"))
                text = d.get("text")
                sender = d.get("sender") or "MeshCore"
                if sender == "MeshCore" and isinstance(text, str) and ": " in text:
                    candidate, body = text.split(": ", 1)
                    if 0 < len(candidate) <= 32 and body.strip() and not candidate.startswith(MARK):
                        sender, text = candidate, body
                ts = d.get("sender_timestamp", d.get("timestamp"))
                dedup_key = (ts, text) if ts is not None else None
                self.receive("MC", d.get("channel_idx"), sender, text, dedup_key)

            async def rx_log(event):
                self.on_mc_rx_log(getattr(event, "payload", None))

            async def disconnected(event):
                lost.set()

            try:
                self.connection("MC")
                if self.cfg["MC"].get("transport") == "ble":
                    self.state("MC", "Waiting for Bluetooth adapter")
                    async with async_ble_slot():
                        if self.stop.is_set() or self.reconnect["MC"].is_set():
                            continue
                        self.state("MC", "Connecting")
                        mc = await asyncio.wait_for(open_mc(self.cfg["MC"]), 60)
                else:
                    mc = await asyncio.wait_for(open_mc(self.cfg["MC"]), 60)
                if not mc:
                    raise RuntimeError("No companion connection")
                mc.subscribe(EventType.CHANNEL_MSG_RECV, rx)
                if hasattr(EventType, "RX_LOG_DATA"):
                    mc.subscribe(EventType.RX_LOG_DATA, rx_log)
                mc.subscribe(EventType.DISCONNECTED, disconnected)
                ch_secret = None
                try:
                    get_ch = getattr(getattr(mc, "commands", None), "get_channel", None)
                    if callable(get_ch):
                        ch_res = await asyncio.wait_for(get_ch(self.cfg["MC"]["channel"]), 5)
                        ch_payload = getattr(ch_res, "payload", None) or {}
                        ch_secret = coerce_psk(
                            ch_payload.get("channel_secret") or ch_payload.get("secret")
                        )
                except Exception:
                    ch_secret = None
                if ch_secret is None and self.cfg["MC"]["channel"] == 0:
                    ch_secret = MC_PUBLIC_PSK
                with self.lock:
                    self.mc_channel_secret = ch_secret
                    self.mc_echo_ready = bool(ch_secret)
                await mc.start_auto_message_fetching()
                if not self.reconnect["MC"].is_set():
                    self.connected("MC")
                next_health = time.monotonic() + 5
                while (
                    not self.stop.is_set()
                    and not lost.is_set()
                    and not self.reconnect["MC"].is_set()
                ):
                    if self.cfg["MC"].get("transport") == "tcp" and time.monotonic() >= next_health:
                        result = await asyncio.wait_for(mc.commands.send_device_query(), 8)
                        if not result or result.type != EventType.DEVICE_INFO:
                            raise RuntimeError("MC TCP device query failed")
                        with self.lock:
                            self.mc_health_at = time.strftime("%Y-%m-%d %H:%M:%S")
                        next_health = time.monotonic() + 5
                    try:
                        item = self.out["MC"].get_nowait()
                    except queue.Empty:
                        await asyncio.sleep(0.2)
                        continue
                    if not self.valid(item):
                        self.log("DROP", "Expired or paused relay")
                        continue
                    result = await asyncio.wait_for(
                        mc.commands.send_chan_msg(self.cfg["MC"]["channel"], item[0]), 20
                    )
                    if result and result.type in (
                        EventType.OK,
                        getattr(EventType, "MSG_OK", EventType.OK),
                    ):
                        self.sent("MC", item)
                    else:
                        self.log("ERROR", "MC send not confirmed: " + str(result))
                    await asyncio.sleep(2)
            except Exception as e:
                self.connection_error("MC", e)
            finally:
                self.state("MC", "Disconnected")
                if self.cfg["MC"].get("transport") == "tcp":
                    with self.lock:
                        while True:
                            try:
                                self.out["MC"].get_nowait()
                            except queue.Empty:
                                break
                if mc:
                    try:
                        await asyncio.wait_for(mc.disconnect(), 5)
                    except Exception:
                        pass
            self.retrying("MC")
            await self.async_wait_retry("MC")

    def start(self):
        def guarded(fn, p):
            try:
                fn()
            except Exception as e:
                if p in self.status:
                    self.state(p, "Error")
                self.log("ERROR", str(e))

        router_thread = threading.Thread(target=self.router, daemon=True)
        router_thread.start()
        self._threads.append(router_thread)

        jobs = (
            [(self.simulate, "MT")]
            if self.sim
            else [(self.mt_worker, "MT"), (lambda: asyncio.run(self.mc_worker()), "MC")]
        )
        jobs.append((self.rf_verifier_worker, "RF"))
        for fn, p in jobs:
            t = threading.Thread(target=guarded, args=(fn, p), daemon=True)
            t.start()
            self._threads.append(t)


def create_server(n, token=None, port=8765, lan=False, lan_auth=None, bind_host=None):
    """Build the local or PIN-protected LAN HTTP server."""
    if not isinstance(port, int) or isinstance(port, bool) or not 0 <= port <= 65535:
        raise ValueError("HTTP port must be 0–65535")
    token = token or secrets.token_urlsafe(24)
    if lan and lan_auth is None:
        lan_auth = LanAuth(os.environ.get("NEXUS_LAN_PIN"))
    scan_lock = threading.Lock()
    cfg = n.cfg
    host_addr = bind_host if bind_host is not None else ("0.0.0.0" if lan else "127.0.0.1")

    class Handler(BaseHTTPRequestHandler):
        def reply(self, data, status=200, typ="application/json", headers=None):
            b = (
                data
                if isinstance(data, bytes)
                else data.encode("utf-8")
                if isinstance(data, str)
                else json.dumps(data).encode("utf-8")
            )
            self.send_response(status)
            self.send_header("Content-Type", typ)
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            if typ.startswith("text/html"):
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'",
                )
            for k, v in (headers or ()):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(b)

        def _valid_host(self):
            return allowed_host(self.headers.get("Host"), self.server.server_port, lan=lan)

        def _authed(self):
            return (not lan) or lan_auth.is_authenticated(self.headers.get("Cookie"))

        def _valid_csrf(self):
            provided = self.headers.get("X-Nexus-Token", "")
            return bool(provided) and secrets.compare_digest(provided, token)

        def do_GET(self):
            if not self._valid_host():
                return self.reply({}, 403)
            if self.path in ("/nexus-logo.png", "/nexus.ico"):
                name = self.path[1:]
                typ = "image/png" if name.endswith(".png") else "image/x-icon"
                return self.reply((ROOT / name).read_bytes(), typ=typ)
            if self.path in ("/Audiowide-Regular.ttf", "/Orbitron.ttf", "/PlusJakartaSans.ttf"):
                f = ROOT / self.path[1:]
                return self.reply(f.read_bytes(), typ="font/ttf") if f.is_file() else self.reply({}, 404)
            if self.path == "/":
                if not self._authed():
                    return self.reply(LAN_LOGIN_HTML, typ="text/html; charset=utf-8")
                html = (ROOT / "dashboard.html").read_text(encoding="utf-8").replace("__TOKEN__", token)
                return self.reply(html, typ="text/html; charset=utf-8")
            if not self._authed():
                return self.reply({"error": "PIN authentication required"}, 401)
            if self.path in ("/network-art.jpg", "/header-art.jpg"):
                return self.reply((ROOT / self.path[1:]).read_bytes(), typ="image/jpeg")
            if self.path == "/api/history":
                with n.lock:
                    rows = n.db.execute(
                        "SELECT time,kind,text FROM events ORDER BY id DESC LIMIT 500"
                    ).fetchall()
                return self.reply([dict(zip(("time", "kind", "text"), r)) for r in reversed(rows)])
            if self.path == "/api/state":
                return self.reply(n.snapshot())
            if self.path == "/api/diagnostic-report":
                state = n.snapshot()
                versions = {}
                for package in ("meshtastic", "meshcore", "bleak", "pycryptodome"):
                    try:
                        versions[package] = importlib.metadata.version(package)
                    except importlib.metadata.PackageNotFoundError:
                        versions[package] = "not installed"
                return self.reply(
                    {
                        "version": VERSION,
                        "simulator": n.sim,
                        "lan": lan,
                        "platform": platform.system(),
                        "os_release": platform.release(),
                        "python": platform.python_version(),
                        "packages": versions,
                        "status": state["status"],
                        "transport": {
                            p: state["config"][p].get("transport", "usb") for p in ("MT", "MC")
                        },
                        "uptime": state["uptime"],
                        "count": state["count"],
                        "attempts": state["attempts"],
                        "mt_disconnects": state["mt_disconnects"],
                        "mt_recoveries": state["mt_recoveries"],
                        "mt_health_at": state["mt_health_at"],
                        "mc_health_at": state["mc_health_at"],
                        "mc_echo_ready": state["mc_echo_ready"],
                        "delivery_counts": state["delivery_counts"],
                        "rf_verifier": state["rf_verifier"],
                        "rf": state["rf"],
                    }
                )
            self.reply({}, 404)

        def do_POST(self):
            if not self._valid_host():
                return self.reply({}, 403)
            if self.path == "/api/login":
                if not lan:
                    return self.reply({"error": "Not found"}, 404)
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length < 512:
                        raise ValueError("Invalid request size")
                    d = json.loads(self.rfile.read(length))
                except Exception as e:
                    return self.reply({"error": str(e)}, 400)
                client_ip = self.client_address[0] if self.client_address else "unknown"
                ok, status, payload, session_token = lan_auth.login(d.get("pin"), client_ip)
                headers = []
                if ok:
                    headers.append(("Set-Cookie", lan_auth.session_cookie_header(session_token)))
                    n.log("SYSTEM", f"LAN dashboard signed in from {client_ip}")
                else:
                    if status == 429 and "retry_after" in payload:
                        headers.append(("Retry-After", str(payload["retry_after"])))
                    n.log("BLOCK", f"Failed LAN PIN attempt from {client_ip}")
                return self.reply(payload, status, headers=headers)

            if self.path == "/api/logout":
                if not lan:
                    return self.reply({"error": "Not found"}, 404)
                if not self._authed():
                    return self.reply({"error": "PIN authentication required"}, 401)
                if not self._valid_csrf():
                    return self.reply({}, 403)
                lan_auth.logout(self.headers.get("Cookie"))
                n.log("SYSTEM", "LAN dashboard signed out")
                return self.reply(
                    {"ok": True},
                    headers=[("Set-Cookie", lan_auth.clear_cookie_header())],
                )

            if not self._authed():
                return self.reply({"error": "PIN authentication required"}, 401)
            if not self._valid_csrf():
                return self.reply({}, 403)
            if self.path != "/api/action":
                return self.reply({"error": "Not found"}, 404)
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length < 8192:
                    raise ValueError("Invalid request size")
                d = json.loads(self.rfile.read(length))
                action = d["action"]
                if action == "toggle":
                    if not isinstance(d["enabled"], bool):
                        raise ValueError("Invalid setting")
                    if d["enabled"] and any(
                        v not in ("Connected", "Simulator") for v in n.snapshot()["status"].values()
                    ):
                        raise ValueError("Connect both radios first")
                    n.toggle(d["enabled"])
                elif action == "settings":
                    if n.sim:
                        raise ValueError("Settings are read-only in simulator")
                    if n.enabled:
                        raise ValueError("Pause forwarding first")
                    new = validate_settings(d, cfg)
                    temp = ROOT / "config.tmp"
                    temp.write_text(json.dumps(new, indent=2), encoding="utf-8")
                    temp.replace(ROOT / "config.json")
                    n.log("SYSTEM", "Settings saved; restart required")
                elif action == "reconnect":
                    n.request_reconnect(d["radio"])
                elif action == "rf_verifier":
                    n.set_rf_verifier(d.get("port", ""))
                elif action == "scan":
                    if n.sim:
                        return self.reply(
                            {
                                "devices": [
                                    {
                                        "name": "Simulated radio",
                                        "address": "00:11:22:33:44:55",
                                        "rssi": -50,
                                        "services": [],
                                    }
                                ]
                            }
                        )
                    if n.enabled:
                        raise ValueError("Pause forwarding before scanning")
                    if not scan_lock.acquire(blocking=False):
                        raise ValueError("Scan already running")
                    try:
                        if not BLE_GATE.acquire(blocking=False):
                            raise ValueError(
                                "Bluetooth adapter busy connecting a radio; retry after connection attempt"
                            )
                        try:
                            return self.reply(
                                {"devices": asyncio.run(asyncio.wait_for(scan_ble(), 25))}
                            )
                        finally:
                            BLE_GATE.release()
                    finally:
                        scan_lock.release()
                elif action in ("send", "inject"):
                    text = d["text"]
                    dest = d["dest"]
                    if not isinstance(text, str) or not text.strip() or len(text.encode("utf-8")) > 120:
                        raise ValueError("Use 1–120 UTF-8 bytes")
                    if dest not in ("MT", "MC", "both"):
                        raise ValueError("Invalid destination")
                    if action == "inject":
                        if not n.sim or dest == "both":
                            raise ValueError("Simulator only")
                        n.receive(dest, cfg[dest]["channel"], "Test node", text)
                    else:
                        targets = ("MT", "MC") if dest == "both" else (dest,)
                        results = [n.enqueue(p, fit("[NEXUS LOCAL] " + text)) for p in targets]
                        if not all(results):
                            raise ValueError("One or more queues rejected message; see log")
                else:
                    raise ValueError("Unknown action")
                self.reply({"ok": True})
            except Exception as e:
                self.reply({"error": str(e)}, 400)

        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer((host_addr, port), Handler)
    server.nexus_token = token
    server.lan_auth = lan_auth
    return server


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--simulate", action="store_true")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument(
        "--lan",
        action="store_true",
        help="Expose PIN-protected dashboard on your trusted local network",
    )
    ap.add_argument("--port", type=int, default=8765, help="Dashboard HTTP port (default: 8765)")
    ap.add_argument(
        "--rf-verifier",
        default=os.environ.get("NEXUS_RF_VERIFIER_PORT", ""),
        help="Optional Nexus GO receiver serial port for independent on-air RF delivery verification",
    )
    args = ap.parse_args()
    if not 1 <= args.port <= 65535:
        raise ValueError("Dashboard port must be 1–65535")

    path = ROOT / "config.json"
    cfg = json.loads((path if path.exists() else ROOT / "config.example.json").read_text(encoding="utf-8"))
    if not args.simulate:
        cfg = validate_settings(cfg, cfg)
    else:
        cfg = {
            k: dict(cfg[k], port="SIM-" + k, transport="usb", address="", host="", channel=0)
            for k in ("MT", "MC")
        } | {"relay_interval_seconds": 5}

    n = Nexus(cfg, args.simulate, lan=args.lan, rf_verifier_port=args.rf_verifier)
    lan_auth = LanAuth(os.environ.get("NEXUS_LAN_PIN")) if args.lan else None
    server = create_server(n, port=args.port, lan=args.lan, lan_auth=lan_auth)
    n.start()
    local_url = f"http://127.0.0.1:{args.port}"
    print(f"Dashboard: {local_url}", flush=True)
    if args.lan:
        lan_ips = lan_ipv4_addresses()
        for ip in lan_ips:
            print(f"LAN Dashboard: http://{ip}:{args.port}", flush=True)
        if not lan_ips:
            print(f"LAN Dashboard: http://<this-pc-ip>:{args.port}", flush=True)
        print(f"LAN Session PIN: {lan_auth.display_pin}", flush=True)
        print(
            "Trusted local Wi-Fi/LAN only (HTTP). Allow Python on Private networks if Windows Firewall prompts.",
            flush=True,
        )
    if not args.no_browser:
        webbrowser.open(local_url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        n.close()


if __name__ == "__main__":
    main()
