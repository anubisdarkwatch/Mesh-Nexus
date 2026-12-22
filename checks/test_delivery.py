import json
import struct
import time
import unittest

import lora_wire
from delivery import (
    MC_PUBLIC_PSK,
    DeliveryTracker,
    build_mc_grp_txt_frame,
    coerce_psk,
    decode_mc_grp_txt,
    parse_mt_routing_ack,
)
from nexus import Nexus


class DeliveryTests(unittest.TestCase):
    def test_parse_mt_routing_ack_and_nak(self):
        ack = parse_mt_routing_ack(
            {
                "from": 1234,
                "fromId": "!000004d2",
                "rxRssi": -72,
                "rxSnr": 6.25,
                "decoded": {"portnum": "ROUTING_APP", "requestId": 9001, "routing": {}},
            }
        )
        self.assertIsNotNone(ack)
        self.assertTrue(ack["is_ack"])
        self.assertEqual(ack["request_id"], 9001)
        self.assertEqual(ack["error_reason"], "NONE")
        self.assertEqual(ack["rssi"], -72)

        nak = parse_mt_routing_ack(
            {
                "decoded": {
                    "portnum": "ROUTING_APP",
                    "requestId": 9002,
                    "routing": {"errorReason": "MAX_RETRANSMIT"},
                }
            }
        )
        self.assertFalse(nak["is_ack"])
        self.assertEqual(nak["error_reason"], "MAX_RETRANSMIT")

        self.assertIsNone(parse_mt_routing_ack({"decoded": {"portnum": "TEXT_MESSAGE_APP"}}))

    def test_mc_grp_txt_roundtrip_and_tamper_rejection(self):
        custom_psk = bytes.fromhex("50efaa43aba25de4ce1e736e8354625a")
        frame = build_mc_grp_txt_frame("Gateway: [NEXUS MT] Alice: hello", custom_psk, hops=2)
        decoded = decode_mc_grp_txt(frame, custom_psk)
        self.assertIsNotNone(decoded)
        self.assertEqual(decoded["hops"], 2)
        self.assertEqual(decoded["text"], "Gateway: [NEXUS MT] Alice: hello")

        # Wrong key rejected
        self.assertIsNone(decode_mc_grp_txt(frame, MC_PUBLIC_PSK))

        # Tampered MAC rejected
        bad = bytearray(frame)
        bad[-1] ^= 0x01
        self.assertIsNone(decode_mc_grp_txt(bytes(bad), custom_psk))

        # Coerce helper accepts bytes or 32-char hex, rejects zero key
        self.assertEqual(coerce_psk(custom_psk.hex()), custom_psk)
        self.assertIsNone(coerce_psk("00" * 16))

    def test_tracker_mt_ack_nak_and_timeout(self):
        tr = DeliveryTracker()
        tx1 = tr.register("MT", "[NEXUS MC] Bob: test1", packet_id=111, channel=0, now=100.0)
        tx2 = tr.register("MT", "[NEXUS MC] Bob: test2", packet_id=222, channel=0, now=100.0)
        tx3 = tr.register("MT", "[NEXUS MC] Bob: test3", packet_id=333, channel=0, now=100.0)

        rec, changed = tr.handle_mt_routing(
            {"request_id": 111, "is_ack": True, "error_reason": "NONE", "rssi": -80, "snr": 4.5},
            now=103.0,
        )
        self.assertTrue(changed)
        self.assertEqual(rec["tx_id"], tx1)
        self.assertEqual(rec["status"], "confirmed")
        self.assertIn("Implicit ACK", rec["detail"])

        # Duplicate ACK does not double-trigger
        _, changed_again = tr.handle_mt_routing(
            {"request_id": 111, "is_ack": True, "error_reason": "NONE"}, now=104.0
        )
        self.assertFalse(changed_again)

        # Explicit NAK
        rec2, changed2 = tr.handle_mt_routing(
            {"request_id": 222, "is_ack": False, "error_reason": "MAX_RETRANSMIT"}, now=115.0
        )
        self.assertTrue(changed2)
        self.assertEqual(rec2["tx_id"], tx2)
        self.assertEqual(rec2["status"], "failed")
        self.assertIn("MAX_RETRANSMIT", rec2["detail"])

        # Timeout expiry for tx3
        self.assertEqual(tr.expire(now=120.0), 0)
        self.assertEqual(tr.expire(now=150.0), 1)
        snap, counts = tr.snapshot()
        self.assertEqual(snap[str(tx3)]["status"], "unconfirmed")
        self.assertEqual(counts["confirmed"], 1)
        self.assertEqual(counts["failed"], 1)
        self.assertEqual(counts["unconfirmed"], 1)

    def test_tracker_mc_repeater_echo_matching(self):
        tr = DeliveryTracker()
        psk = bytes.fromhex("11223344556677889900aabbccddeeff")
        tx = tr.register("MC", "[NEXUS MT] Alice: ping", channel=2, now=200.0)

        # Zero-hop self frame must NOT count as a repeater echo
        self_frame = build_mc_grp_txt_frame("MyBridge: [NEXUS MT] Alice: ping", psk, hops=0)
        rec, _ = tr.handle_mc_rx_log({"payload": self_frame.hex(), "rssi": -50, "snr": 9.0}, psk, now=201.0)
        self.assertIsNone(rec)

        # Unrelated channel message must NOT falsely confirm
        other = build_mc_grp_txt_frame("Stranger: totally different message", psk, hops=1)
        rec, _ = tr.handle_mc_rx_log({"payload": other.hex(), "rssi": -90, "snr": 1.0}, psk, now=201.5)
        self.assertIsNone(rec)

        # Genuine repeater echo (1 hop) confirms!
        echo1 = build_mc_grp_txt_frame("MyBridge: [NEXUS MT] Alice: ping", psk, hops=1)
        rec, first = tr.handle_mc_rx_log({"payload": echo1.hex(), "rssi": -74, "snr": 5.5}, psk, now=202.0)
        self.assertIsNotNone(rec)
        self.assertTrue(first)
        self.assertEqual(rec["tx_id"], tx)
        self.assertEqual(rec["status"], "confirmed")
        self.assertEqual(rec["repeats"], 1)
        self.assertIn("1x · 1 hop", rec["detail"])
        self.assertIn("-74 dBm", rec["detail"])

        # Second repeater echo increments repeat count without re-logging first_confirm
        echo2 = build_mc_grp_txt_frame("MyBridge: [NEXUS MT] Alice: ping", psk, hops=2)
        rec2, first2 = tr.handle_mc_rx_log({"payload": echo2.hex(), "rssi": -88, "snr": 2.0}, psk, now=203.0)
        self.assertIsNotNone(rec2)
        self.assertFalse(first2)
        self.assertEqual(rec2["repeats"], 2)
        self.assertIn("2x · 2 hops", rec2["detail"])

    def test_nexus_integration_mt_ack_and_mc_echo(self):
        n = Nexus(
            {"MT": {"channel": 0}, "MC": {"channel": 0}, "relay_interval_seconds": 5},
            sim=True,
        )
        n.sim = False
        try:
            n.mc_channel_secret = MC_PUBLIC_PSK
            n.mc_echo_ready = True

            # MT send + implicit ACK
            mt_item = ("[NEXUS MC] Bob: hi", "MC → MT", n.epoch, time.monotonic())
            tx_mt = n.sent("MT", mt_item, packet_id=7777)
            seq_before = n.snapshot()["event_seq"]
            n.on_mt_routing(
                parse_mt_routing_ack(
                    {"decoded": {"portnum": "ROUTING_APP", "requestId": 7777, "routing": {}}}
                )
            )
            snap = n.snapshot()
            self.assertGreater(snap["event_seq"], seq_before)
            self.assertEqual(snap["deliveries"][str(tx_mt)]["status"], "confirmed")
            self.assertTrue(any(e["kind"] == "MT ACK" for e in snap["events"]))

            # MC send + repeater echo
            mc_item = ("[NEXUS MT] Alice: hey", "MT → MC", n.epoch, time.monotonic())
            tx_mc = n.sent("MC", mc_item)
            echo = build_mc_grp_txt_frame("NexusMC: [NEXUS MT] Alice: hey", MC_PUBLIC_PSK, hops=1)
            n.on_mc_rx_log({"payload": echo.hex(), "rssi": -70, "snr": 7.0})
            snap2 = n.snapshot()
            self.assertEqual(snap2["deliveries"][str(tx_mc)]["status"], "confirmed")
            self.assertEqual(snap2["delivery_counts"]["confirmed"], 2)
            self.assertTrue(any(e["kind"] == "MC ACK" for e in snap2["events"]))
        finally:
            n.close()

    def test_level3_rf_verifier_mt_and_mc_via_nexus_go_serial(self):
        n = Nexus(
            {
                "MT": {"port": "COM3", "transport": "usb", "channel": 0},
                "MC": {"port": "COM4", "transport": "usb", "channel": 0},
                "relay_interval_seconds": 5,
            },
            sim=True,
        )
        n.sim = False
        try:
            # Port collision with MT/MC rejected; separate COM7 accepted
            with self.assertRaises(ValueError):
                n.set_rf_verifier("COM3")
            n.set_rf_verifier("COM7")
            self.assertEqual(n.rf_verifier_info()["port"], "COM7")

            # 1) MT TX verified on air by packet_id (works even on encrypted private channels)
            tx_mt = n.sent("MT", ("[NEXUS MC] Bob: bench", "MC → MT", n.epoch, time.monotonic()), packet_id=54321)
            ch_hash = lora_wire.meshtastic_channel_hash("LongFast")
            mt_frame = struct.pack("<IIIBBBB", 0xFFFFFFFF, 0x11223344, 54321, 0x63, ch_hash, 0, 0) + b"\xde\xad\xbe\xef"
            mt_line = json.dumps({
                "event": "rx",
                "board": "T-Deck Plus",
                "profile": "MT LongFast",
                "rssi": -66.0,
                "snr": 8.5,
                "hex": mt_frame.hex(),
            })
            rec_mt = n.on_rf_verifier_line("COM7", mt_line)
            self.assertIsNotNone(rec_mt)
            self.assertEqual(rec_mt["tx_id"], tx_mt)
            self.assertEqual(rec_mt["status"], "rf_verified")
            self.assertTrue(rec_mt["rf_verified"])
            self.assertIn("T-Deck Plus", rec_mt["detail"])

            # 2) MC TX verified on air even with hops=0 (direct RF capture by separate radio)
            n.mc_channel_secret = MC_PUBLIC_PSK
            tx_mc = n.sent("MC", ("[NEXUS MT] Alice: bench", "MT → MC", n.epoch, time.monotonic()))
            mc_frame = build_mc_grp_txt_frame("NexusMC: [NEXUS MT] Alice: bench", MC_PUBLIC_PSK, hops=0)
            mc_line = json.dumps({
                "event": "rx",
                "board": "T-Deck Plus",
                "profile": "MC US",
                "rssi": -69.0,
                "snr": 7.5,
                "hex": mc_frame.hex(),
            })
            rec_mc = n.on_rf_verifier_line("COM7", mc_line)
            self.assertIsNotNone(rec_mc)
            self.assertEqual(rec_mc["tx_id"], tx_mc)
            self.assertEqual(rec_mc["status"], "rf_verified")

            snap = n.snapshot()
            self.assertEqual(snap["delivery_counts"]["rf_verified"], 2)
            self.assertEqual(snap["rf_verifier"]["rx_count"], 2)
            self.assertEqual(snap["rf_verifier"]["board"], "T-Deck Plus")
            self.assertTrue(any(e["kind"] == "RF VERIFY" for e in snap["events"]))

            # Detach cleanly
            n.set_rf_verifier("")
            self.assertEqual(n.rf_verifier_info()["status"], "Disabled")
        finally:
            n.close()


if __name__ == "__main__":
    unittest.main()
