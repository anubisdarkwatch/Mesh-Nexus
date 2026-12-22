"""Unit tests for Nexus GO anubis-serial-v1 JSON protocol & multi-slave aggregator."""

import json
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from Bridge import lora_wire, nexus_go_serial


class NexusGoSerialTests(unittest.TestCase):
    def test_build_command_format(self):
        raw = nexus_go_serial.build_command("role", role="slave_mt")
        self.assertTrue(raw.endswith(b"\n"))
        obj = json.loads(raw.decode("utf-8"))
        self.assertEqual(obj, {"cmd": "role", "role": "slave_mt"})

    def test_parse_ignores_plain_console_lines(self):
        self.assertIsNone(nexus_go_serial.parse_serial_line("NEXUS GO 0.2.4-dev / RX ONLY"))
        self.assertIsNone(nexus_go_serial.parse_serial_line("{broken json"))

    def test_parse_meshtastic_rx_event(self):
        ch_hash = lora_wire.meshtastic_channel_hash("LongFast")
        hdr = struct.pack("<IIIBBBB", 0xFFFFFFFF, 0x12345678, 42, 0x63, ch_hash, 0, 0)
        frame = hdr + b"\x00\x01\x02\x03"
        line = json.dumps({
            "event": "rx",
            "proto": "anubis-serial-v1",
            "board": "XIAO B2B",
            "role": "slave_mt",
            "profile": "MT LongFast",
            "bytes": len(frame),
            "rssi": -92.5,
            "snr": 7.5,
            "hex": frame.hex(),
        })
        ev = nexus_go_serial.parse_serial_line(line)
        self.assertIsNotNone(ev)
        self.assertEqual(ev["decoded"]["network"], "meshtastic")
        self.assertEqual(ev["decoded"]["source"], "!12345678")
        self.assertEqual(ev["decoded"]["destination"], "^all")

    def test_parse_meshcore_rx_event(self):
        # route=FLOOD(1), payload_type=GRP_TXT(5), path_len=0, channel_hash=MC_PUBLIC_HASH
        hdr = (5 << 2) | 1
        frame = bytes([hdr, 0, lora_wire.MC_PUBLIC_HASH, 0xAA, 0xBB])
        line = json.dumps({
            "event": "rx",
            "proto": "anubis-serial-v1",
            "role": "slave_mc",
            "profile": "MC US",
            "bytes": len(frame),
            "rssi": -88.0,
            "snr": 9.0,
            "hex": frame.hex(),
        })
        ev = nexus_go_serial.parse_serial_line(line)
        self.assertEqual(ev["decoded"]["network"], "meshcore")
        self.assertEqual(ev["decoded"]["payload_type"], "GRP_TXT")
        self.assertTrue(ev["decoded"]["is_public_channel"])

    def test_parse_lorawan_rx_event(self):
        # Unconfirmed Uplink (mtype=2 -> 0x40), DevAddr for TTN NetID 0x000013 (type 0, 6-bit NwkID=0x13 -> top bits 0|010011 = 0x26)
        dev_addr = (0x13 << 25) | 0x00001234
        frame = bytes([0x40]) + struct.pack("<I", dev_addr) + bytes([0x00, 0x01, 0x00, 0x01, 0xAA, 0xBB, 0xCC, 0xDD])
        line = json.dumps({
            "event": "rx",
            "proto": "anubis-serial-v1",
            "role": "slave_lw",
            "profile": "LoRaWAN US",
            "bytes": len(frame),
            "rssi": -101.0,
            "snr": 3.0,
            "hex": frame.hex(),
        })
        ev = nexus_go_serial.parse_serial_line(line)
        self.assertEqual(ev["decoded"]["network"], "lorawan")
        self.assertEqual(ev["decoded"]["operator"], "The Things Network")

    def test_multi_slave_aggregator(self):
        agg = nexus_go_serial.MultiSlaveAggregator()
        agg.ingest_line("COM7", json.dumps({
            "ok": True, "type": "state", "board": "XIAO B2B",
            "role": "slave_mt", "profile": "MT LongFast", "rx_ready": True,
        }), now=100.0)
        agg.ingest_line("COM8", json.dumps({
            "event": "rx", "board": "XIAO B2B", "role": "slave_mc",
            "profile": "MC US", "rssi": -84.0, "snr": 6.5,
            "hex": bytes([(5 << 2) | 1, 0, lora_wire.MC_PUBLIC_HASH]).hex(),
        }), now=101.0)
        summary = agg.summary()
        self.assertEqual(summary["slave_count"], 2)
        self.assertEqual(summary["total_events"], 1)
        self.assertEqual(summary["slaves"]["COM7"]["role"], "slave_mt")
        self.assertEqual(summary["slaves"]["COM8"]["rx_count"], 1)


if __name__ == "__main__":
    unittest.main()
