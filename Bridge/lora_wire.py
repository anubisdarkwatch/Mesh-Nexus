"""Zero-protobuf-dependency raw LoRa wire diagnostics for Mesh Nexus.

Decodes and validates raw over-the-air frames for:
  - Meshtastic (16-byte header, hop count, via_mqtt flag, all 10 preset channel hashes,
    optional default-key AES-CTR NodeInfo/Position/Text decode)
  - MeshCore (header route/payload type, ADVERT pubkey/role/GPS/name, optional Ed25519 verify,
    Public channel hash check)
  - LoRaWAN (DevAddr NetID operator identification to distinguish utility/IoT traffic from mesh)
"""

from __future__ import annotations

import hashlib
import math
import struct
from typing import Dict, List, Optional, Tuple

MT_DEFAULT_KEY = bytes.fromhex("d4f1bb3a20290759f0bcffabcf4e6901")
MT_PRESETS = (
    "LongFast",
    "LongSlow",
    "LongTurbo",
    "LongMod",
    "LongModerate",
    "MediumFast",
    "MediumSlow",
    "ShortFast",
    "ShortSlow",
    "ShortTurbo",
)
MT_ROLES = {
    0: "CLIENT", 1: "CLIENT_MUTE", 2: "ROUTER", 3: "ROUTER_CLIENT",
    4: "REPEATER", 5: "TRACKER", 6: "SENSOR", 7: "TAK",
    8: "CLIENT_HIDDEN", 9: "LOST_AND_FOUND", 10: "TAK_TRACKER",
    11: "ROUTER_LATE", 12: "CLIENT_BASE",
}

MC_PUBLIC_PSK = bytes.fromhex("8b3387e9c5cdea6ac9e5edbaa115cd72")
MC_PUBLIC_HASH = hashlib.sha256(MC_PUBLIC_PSK).digest()[0]
MC_ROLES = {1: "COMPANION", 2: "REPEATER", 3: "ROOM_SERVER", 4: "SENSOR"}
MC_TYPES = {
    0: "REQ", 1: "RESPONSE", 2: "TXT_MSG", 3: "ACK", 4: "ADVERT",
    5: "GRP_TXT", 6: "GRP_DATA", 7: "ANON_REQ", 8: "PATH", 9: "TRACE",
}

_LORAWAN_BITS = (6, 6, 9, 11, 12, 13, 15, 17)
LORAWAN_NETIDS = {
    0x000002: "Actility", 0x000004: "Swisscom", 0x000009: "Senet", 0x00000A: "KPN",
    0x00000F: "Orange", 0x000013: "The Things Network", 0x000015: "Cisco",
    0x000018: "Loriot", 0x000022: "Comcast / MachineQ", 0x000038: "Charter",
    0x000039: "Amazon", 0x00003B: "Semtech", 0x00003C: "Helium",
    0x600010: "Senet", 0x600013: "Actility", 0x60001C: "MachineQ / Comcast",
    0x600020: "Spectrum", 0x600028: "Charter", 0x60002B: "Amazon",
    0x60002D: "Decentralized Wireless Foundation", 0xC0002E: "Spectrum",
    0xC00053: "Decentralized Wireless Foundation", 0xC00058: "The Things Network Foundation",
}


def meshtastic_channel_hash(name: str, key: bytes = MT_DEFAULT_KEY) -> int:
    val = 0
    for b in name.encode("utf-8") + key:
        val ^= b
    return val


MT_PRESET_HASHES: Dict[int, List[str]] = {}
for _p in MT_PRESETS:
    MT_PRESET_HASHES.setdefault(meshtastic_channel_hash(_p), []).append(_p)


def _read_varint(buf: bytes, pos: int) -> Tuple[int, int]:
    out = 0
    for shift in range(0, 70, 7):
        if pos >= len(buf):
            raise ValueError("truncated varint")
        b = buf[pos]
        pos += 1
        out |= (b & 0x7F) << shift
        if b < 0x80:
            return out, pos
    raise ValueError("varint overflow")


def parse_protobuf_fields(buf: bytes, max_fields: int = 96) -> Dict[int, Tuple[int, object]]:
    out: Dict[int, Tuple[int, object]] = {}
    pos = 0
    while pos < len(buf):
        if len(out) >= max_fields:
            raise ValueError("too many protobuf fields")
        tag, pos = _read_varint(buf, pos)
        field_num, wire = tag >> 3, tag & 7
        if field_num < 1:
            raise ValueError("invalid protobuf tag")
        if wire == 0:
            val, pos = _read_varint(buf, pos)
        elif wire in (1, 5):
            sz = 8 if wire == 1 else 4
            if pos + sz > len(buf):
                raise ValueError("truncated fixed field")
            val, pos = buf[pos:pos + sz], pos + sz
        elif wire == 2:
            sz, pos = _read_varint(buf, pos)
            if pos + sz > len(buf):
                raise ValueError("truncated length-delimited field")
            val, pos = buf[pos:pos + sz], pos + sz
        else:
            raise ValueError(f"unsupported wire type {wire}")
        out[field_num] = (wire, val)
    return out


def _aes_ctr_decrypt(key: bytes, nonce: bytes, data: bytes) -> Optional[bytes]:
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        dec = Cipher(algorithms.AES(key), modes.CTR(nonce)).decryptor()
        return dec.update(data) + dec.finalize()
    except Exception:
        return None


def _verify_ed25519(pubkey: bytes, msg: bytes, sig: bytes) -> Optional[bool]:
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        try:
            Ed25519PublicKey.from_public_bytes(pubkey).verify(sig, msg)
            return True
        except (ValueError, InvalidSignature):
            return False
    except Exception:
        return None


def decode_meshtastic_raw(raw: bytes, *, decrypt_default: bool = True) -> dict:
    """Decode a raw Meshtastic LoRa frame (16-byte header + encrypted protobuf)."""
    if len(raw) <= 16:
        raise ValueError("Meshtastic frame too short")
    dest, src, pkt_id, flags, ch_hash, _next_hop, _relay = struct.unpack("<IIIBBBB", raw[:16])
    if src in (0, 0xFFFFFFFF):
        raise ValueError("invalid Meshtastic source node")
    hop_limit = flags & 0x07
    hop_start = (flags >> 5) & 0x07
    via_mqtt = bool(flags & 0x10)
    hops = (hop_start - hop_limit) if (hop_start and hop_start >= hop_limit) else None

    result: dict = {
        "network": "meshtastic",
        "source": f"!{src:08x}",
        "destination": "^all" if dest == 0xFFFFFFFF else f"!{dest:08x}",
        "packet_id": pkt_id,
        "channel_hash": ch_hash,
        "matching_presets": list(MT_PRESET_HASHES.get(ch_hash, [])),
        "hops": hops,
        "via_mqtt": via_mqtt,
    }

    if decrypt_default and ch_hash in MT_PRESET_HASHES:
        nonce = struct.pack("<QII", pkt_id, src, 0)
        plain = _aes_ctr_decrypt(MT_DEFAULT_KEY, nonce, raw[16:])
        if plain is not None:
            try:
                f = parse_protobuf_fields(plain)
                port_entry = f.get(1)
                body_entry = f.get(2)
                if port_entry and port_entry[0] == 0:
                    port = int(port_entry[1])
                    body = body_entry[1] if (body_entry and body_entry[0] == 2) else b""
                    result["portnum"] = port
                    if port == 1 and isinstance(body, (bytes, bytearray)):
                        result["text"] = body.decode("utf-8", errors="replace").strip()[:240]
                    elif port == 4 and isinstance(body, (bytes, bytearray)):
                        uf = parse_protobuf_fields(body)
                        if 2 in uf and uf[2][0] == 2:
                            result["long_name"] = uf[2][1].decode("utf-8", errors="replace").strip()[:40]
                        if 3 in uf and uf[3][0] == 2:
                            result["short_name"] = uf[3][1].decode("utf-8", errors="replace").strip()[:8]
                        if 7 in uf and uf[7][0] == 0:
                            result["role"] = MT_ROLES.get(int(uf[7][1]), "CLIENT")
                    elif port == 3 and isinstance(body, (bytes, bytearray)):
                        pf = parse_protobuf_fields(body)
                        if 1 in pf and 2 in pf and pf[1][0] == 5 and pf[2][0] == 5:
                            lat = struct.unpack("<i", pf[1][1])[0] / 1e7
                            lon = struct.unpack("<i", pf[2][1])[0] / 1e7
                            if -90 <= lat <= 90 and -180 <= lon <= 180 and (abs(lat) > 1e-6 or abs(lon) > 1e-6):
                                result["lat"] = round(lat, 7)
                                result["lon"] = round(lon, 7)
            except (ValueError, struct.error):
                pass
    return result


def decode_meshcore_raw(raw: bytes, *, verify_signature: bool = True) -> dict:
    """Decode a raw MeshCore LoRa packet (header, path, ADVERT metadata & optional Ed25519 check)."""
    if len(raw) < 3:
        raise ValueError("MeshCore frame too short")
    hdr = raw[0]
    route_type = hdr & 0x03
    payload_type = (hdr >> 2) & 0x0F
    path_pos = 5 if route_type in (0, 3) else 1
    if path_pos >= len(raw):
        raise ValueError("MeshCore frame too short for path header")
    path_field = raw[path_pos]
    hash_size = ((path_field >> 6) & 0x03) + 1
    hops = path_field & 0x3F
    off = path_pos + 1 + hops * hash_size
    if off >= len(raw):
        raise ValueError("MeshCore payload offset out of range")
    payload = raw[off:]

    out: dict = {
        "network": "meshcore",
        "route_type": route_type,
        "payload_type": MC_TYPES.get(payload_type, f"TYPE_{payload_type}"),
        "hops": hops,
        "path_hash_bytes": hash_size,
    }

    if payload_type == 4 and len(payload) >= 100:  # ADVERT
        pubkey = payload[0:32]
        timestamp = struct.unpack_from("<I", payload, 32)[0]
        signature = payload[36:100]
        app_data = payload[100:]
        out["node_id"] = pubkey[:8].hex()
        out["public_key"] = pubkey.hex()
        out["timestamp"] = timestamp
        if verify_signature:
            signed_msg = pubkey + struct.pack("<I", timestamp) + app_data
            out["signature_valid"] = _verify_ed25519(pubkey, signed_msg, signature)
        if app_data:
            flags = app_data[0]
            out["role"] = MC_ROLES.get(flags & 0x0F, "UNKNOWN")
            ap = 1
            if (flags & 0x10) and ap + 8 <= len(app_data):
                lat_i, lon_i = struct.unpack_from("<ii", app_data, ap)
                lat, lon = lat_i / 1e6, lon_i / 1e6
                if math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180:
                    out["lat"] = round(lat, 6)
                    out["lon"] = round(lon, 6)
                ap += 8
            if flags & 0x20:
                ap += 2
            if flags & 0x40:
                ap += 2
            if (flags & 0x80) and ap < len(app_data):
                out["name"] = app_data[ap:].split(b"\x00", 1)[0].decode("utf-8", errors="replace").strip()[:32]
    elif payload_type == 5 and len(payload) >= 1:  # GRP_TXT
        out["channel_hash"] = payload[0]
        out["is_public_channel"] = payload[0] == MC_PUBLIC_HASH

    return out


def identify_lorawan_operator(raw: bytes) -> Optional[dict]:
    """Identify a LoRaWAN data frame's NetID operator (helps filter non-mesh LoRa noise)."""
    if len(raw) < 12:
        return None
    mtype = raw[0] >> 5
    major = raw[0] & 0x03
    if major != 0 or mtype not in (2, 3, 4, 5):
        return None
    fopts = raw[5] & 0x0F
    if 8 + fopts > len(raw) - 4:
        return None
    dev_addr = struct.unpack_from("<I", raw, 1)[0]
    kind = 0
    while kind < 7 and (dev_addr & (0x80000000 >> kind)):
        kind += 1
    bits = _LORAWAN_BITS[kind]
    nwk_id = ((dev_addr << (kind + 1)) & 0xFFFFFFFF) >> (32 - bits)
    mask = (1 << bits) - 1
    for net_id, name in LORAWAN_NETIDS.items():
        if (net_id >> 21) == kind and (net_id & mask) == nwk_id:
            return {
                "network": "lorawan",
                "net_id": f"0x{net_id:06X}",
                "operator": name,
                "dev_addr": f"0x{dev_addr:08X}",
                "is_uplink": mtype in (2, 4),
            }
    return None
