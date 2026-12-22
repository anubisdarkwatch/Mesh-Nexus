"""anubis-serial-v1 JSON Serial Client & Multi-Slave Aggregator for Nexus GO.

Lets Mesh Nexus (or any Python host) drive one or multiple Nexus GO SX1262
receivers over USB-CDC using the unified JSON Serial API, including dedicated
zero-drop slave roles (`slave_mt`, `slave_mc`, `slave_lw`), and decodes raw
over-the-air hex frames via `lora_wire`.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

try:
    from Bridge import lora_wire
except ImportError:
    import lora_wire  # type: ignore


VALID_ROLES = ("standalone", "slave_mt", "slave_mc", "slave_lw")
VALID_MODES = ("mt", "mc", "lw", "alt", "cad")


def build_command(cmd: str, **kwargs) -> bytes:
    """Serialize a newline-delimited anubis-serial-v1 JSON command."""
    payload = {"cmd": cmd}
    payload.update(kwargs)
    return (json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8")


def parse_serial_line(line: str, *, decrypt_default: bool = True, verify_signature: bool = True) -> Optional[dict]:
    """Parse one JSON line from Nexus GO and enrich `rx` events via lora_wire."""
    text = line.strip()
    if not text or not text.startswith("{"):
        return None
    try:
        msg = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(msg, dict):
        return None

    if msg.get("event") == "rx" and isinstance(msg.get("hex"), str):
        try:
            raw = bytes.fromhex(msg["hex"])
        except ValueError:
            msg["decode_error"] = "invalid hex"
            return msg

        profile = str(msg.get("profile", "")).lower()
        decoded = None
        if "mt" in profile or "meshtastic" in profile:
            try:
                decoded = lora_wire.decode_meshtastic_raw(raw, decrypt_default=decrypt_default)
            except ValueError as exc:
                msg["decode_error"] = str(exc)
        elif "mc" in profile or "meshcore" in profile:
            try:
                decoded = lora_wire.decode_meshcore_raw(raw, verify_signature=verify_signature)
            except ValueError as exc:
                msg["decode_error"] = str(exc)
        elif "lorawan" in profile or "lw" in profile:
            decoded = lora_wire.identify_lorawan_operator(raw) or {"network": "lorawan", "operator": "Unknown"}

        if decoded is not None:
            msg["decoded"] = decoded
    return msg


@dataclass
class SlaveNodeState:
    port: str
    role: str = "standalone"
    board: str = ""
    profile: str = ""
    rx_ready: bool = False
    rx_count: int = 0
    last_rssi: Optional[float] = None
    last_snr: Optional[float] = None
    last_seen: float = 0.0
    last_status: dict = field(default_factory=dict)


class MultiSlaveAggregator:
    """Aggregates parsed JSON telemetry & RX frames from multiple Nexus GO slaves."""

    def __init__(self, max_events: int = 200) -> None:
        self.max_events = max_events
        self.slaves: Dict[str, SlaveNodeState] = {}
        self.events: List[dict] = []

    def ingest_line(self, port: str, line: str, *, now: Optional[float] = None) -> Optional[dict]:
        parsed = parse_serial_line(line)
        if parsed is None:
            return None
        ts = time.time() if now is None else now
        node = self.slaves.setdefault(port, SlaveNodeState(port=port))
        node.last_seen = ts
        if "board" in parsed:
            node.board = str(parsed["board"])
        if "role" in parsed:
            node.role = str(parsed["role"])
        if "profile" in parsed:
            node.profile = str(parsed["profile"])

        if parsed.get("type") == "state":
            node.rx_ready = bool(parsed.get("rx_ready", False))
            node.last_status = parsed
        elif parsed.get("event") == "rx":
            node.rx_ready = True
            node.rx_count += 1
            if "rssi" in parsed:
                node.last_rssi = float(parsed["rssi"])
            if "snr" in parsed:
                node.last_snr = float(parsed["snr"])
            enriched = dict(parsed)
            enriched["port"] = port
            enriched["received_at"] = ts
            self.events.append(enriched)
            if len(self.events) > self.max_events:
                del self.events[:-self.max_events]
        return parsed

    def summary(self) -> dict:
        return {
            "slave_count": len(self.slaves),
            "total_events": len(self.events),
            "slaves": {
                port: {
                    "role": st.role,
                    "board": st.board,
                    "profile": st.profile,
                    "rx_ready": st.rx_ready,
                    "rx_count": st.rx_count,
                    "last_rssi": st.last_rssi,
                    "last_snr": st.last_snr,
                }
                for port, st in self.slaves.items()
            },
        }
