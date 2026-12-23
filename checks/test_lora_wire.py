import struct
import unittest

from lora_wire import (
    MC_PUBLIC_HASH,
    decode_meshcore_raw,
    decode_meshtastic_raw,
    identify_lorawan_operator,
    meshtastic_channel_hash,
)


class LoraWireTests(unittest.TestCase):
    def test_meshtastic_header_and_preset_hashes(self):
        lf_hash = meshtastic_channel_hash("LongFast")
        self.assertEqual(lf_hash, 0x08)
        # flags: hop_start=3 (0x60) | via_mqtt=1 (0x10) | hop_limit=1 (0x01) = 0x71 -> hops=2
        hdr = struct.pack("<IIIBBBB", 0xFFFFFFFF, 0x12345678, 42, 0x71, lf_hash, 0, 0)
        decoded = decode_meshtastic_raw(hdr + b"\x00\x01\x02\x03", decrypt_default=False)
        self.assertEqual(decoded["source"], "!12345678")
        self.assertEqual(decoded["destination"], "^all")
        self.assertEqual(decoded["hops"], 2)
        self.assertTrue(decoded["via_mqtt"])
        self.assertIn("LongFast", decoded["matching_presets"])

    def test_meshcore_advert_and_public_channel(self):
        pubkey = bytes(range(32))
        sig = bytes([0xAA] * 64)
        # app_data: role=2 (REPEATER) | has_latlon (0x10) | has_name (0x80) = 0x92
        app = bytes([0x92]) + struct.pack("<ii", int(47.6205 * 1e6), int(-122.3212 * 1e6)) + b"NexusRpt"
        # hdr: route_type=1 (FLOOD), payload_type=4 (ADVERT -> 4<<2=0x10) -> 0x11, path_len=1, path=[0x55]
        frame = bytes([0x11, 0x01, 0x55]) + pubkey + struct.pack("<I", 1797620000) + sig + app
        dec = decode_meshcore_raw(frame, verify_signature=False)
        self.assertEqual(dec["payload_type"], "ADVERT")
        self.assertEqual(dec["role"], "REPEATER")
        self.assertEqual(dec["name"], "NexusRpt")
        self.assertAlmostEqual(dec["lat"], 47.6205, places=4)

        grp = bytes([0x15, 0x00, MC_PUBLIC_HASH, 0x01, 0x02])
        dec_grp = decode_meshcore_raw(grp, verify_signature=False)
        self.assertEqual(dec_grp["payload_type"], "GRP_TXT")
        self.assertTrue(dec_grp["is_public_channel"])
        self.assertEqual(dec_grp["path_hash_bytes"], 1)

    def test_meshcore_v114_multibyte_paths(self):
        # 2-byte path hash (01 << 6 = 0x40), 2 hops (0x42) -> 4 path bytes
        grp_2b = bytes([0x15, 0x42, 0xAA, 0xBB, 0xCC, 0xDD, MC_PUBLIC_HASH, 0x11, 0x22])
        dec_2b = decode_meshcore_raw(grp_2b, verify_signature=False)
        self.assertEqual(dec_2b["payload_type"], "GRP_TXT")
        self.assertEqual(dec_2b["path_hash_bytes"], 2)
        self.assertEqual(dec_2b["hops"], 2)
        self.assertTrue(dec_2b["is_public_channel"])

        # 3-byte path hash (10 << 6 = 0x80), 1 hop (0x81) -> 3 path bytes
        grp_3b = bytes([0x15, 0x81, 0x10, 0x20, 0x30, MC_PUBLIC_HASH, 0x33, 0x44])
        dec_3b = decode_meshcore_raw(grp_3b, verify_signature=False)
        self.assertEqual(dec_3b["path_hash_bytes"], 3)
        self.assertEqual(dec_3b["hops"], 1)
        self.assertTrue(dec_3b["is_public_channel"])

    def test_lorawan_operator_filter(self):
        # Unconfirmed Data Up (0x40), TTN DevAddr 0x26001234
        pkt = bytes([0x40]) + struct.pack("<I", 0x26001234) + bytes([0x00, 0x01, 0x00, 0x01, 0xAA, 0xBB, 0xCC])
        op = identify_lorawan_operator(pkt)
        self.assertIsNotNone(op)
        self.assertEqual(op["operator"], "The Things Network")
        self.assertTrue(op["is_uplink"])


if __name__ == "__main__":
    unittest.main()
