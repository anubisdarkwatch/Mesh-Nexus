"""Over-the-air delivery confirmation tracking for Mesh Nexus.

Level 1 (Meshtastic): tracks outgoing packet IDs sent with wantAck=True against
incoming ROUTING_APP responses (implicit ACK when another node rebroadcasts, or
explicit NAK such as MAX_RETRANSMIT).

Level 2 (MeshCore): watches EventType.RX_LOG_DATA raw RF frames, verifies the
channel hash + truncated HMAC-SHA256, decrypts GRP_TXT payloads with the
channel's 16-byte PSK, and confirms repeater rebroadcasts (hops >= 1).
"""

from __future__ import annotations

import hashlib
import hmac
import struct
import time
from collections import deque
from typing import Any, Dict, Optional, Tuple

MC_PUBLIC_PSK = bytes.fromhex("8b3387e9c5cdea6ac9e5edbaa115cd72")
MT_CONFIRM_TIMEOUT_S = 45.0
MC_CONFIRM_TIMEOUT_S = 20.0


def _aes_ecb_decrypt(key: bytes, data: bytes) -> Optional[bytes]:
    if len(key) < 16 or not data or len(data) % 16 != 0:
        return None
    k = key[:16]
    try:
        from Crypto.Cipher import AES  # pycryptodome

        return AES.new(k, AES.MODE_ECB).decrypt(data)
    except Exception:
        pass
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        dec = Cipher(algorithms.AES(k), modes.ECB()).decryptor()
        return dec.update(data) + dec.finalize()
    except Exception:
        return None


def _aes_ecb_encrypt(key: bytes, data: bytes) -> Optional[bytes]:
    if len(key) < 16 or not data or len(data) % 16 != 0:
        return None
    k = key[:16]
    try:
        from Crypto.Cipher import AES

        return AES.new(k, AES.MODE_ECB).encrypt(data)
    except Exception:
        pass
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        enc = Cipher(algorithms.AES(k), modes.ECB()).encryptor()
        return enc.update(data) + enc.finalize()
    except Exception:
        return None


def coerce_psk(raw: Any) -> Optional[bytes]:
    """Normalize a MeshCore channel secret (16/32 bytes or hex string) into bytes."""
    if raw is None:
        return None
    if isinstance(raw, (bytes, bytearray)):
        b = bytes(raw)
    elif isinstance(raw, str):
        s = raw.strip().replace(" ", "")
        if len(s) not in (32, 64):
            return None
        try:
            b = bytes.fromhex(s)
        except ValueError:
            return None
    else:
        return None
    if len(b) < 16 or all(x == 0 for x in b[:16]):
        return None
    return b[:16]


def parse_mt_routing_ack(packet: Optional[dict]) -> Optional[dict]:
    """Extract request_id and ACK/NAK status from a Meshtastic ROUTING_APP packet."""
    if not isinstance(packet, dict):
        return None
    decoded = packet.get("decoded")
    if not isinstance(decoded, dict):
        return None
    req_id = decoded.get("requestId")
    if req_id is None:
        return None
    try:
        req_id = int(req_id)
    except (TypeError, ValueError):
        return None
    if req_id <= 0:
        return None

    routing = decoded.get("routing")
    if not isinstance(routing, dict):
        # Accept packets explicitly tagged ROUTING_APP even if routing subdict is empty
        if decoded.get("portnum") != "ROUTING_APP":
            return None
        routing = {}

    reason = routing.get("errorReason")
    if reason is None or reason == "" or reason == 0 or reason == "NONE":
        reason_str = "NONE"
        is_ack = True
    else:
        reason_str = str(reason)
        is_ack = False

    rssi = packet.get("rxRssi")
    snr = packet.get("rxSnr")
    return {
        "request_id": req_id,
        "is_ack": is_ack,
        "error_reason": reason_str,
        "ack_from": packet.get("fromId") or packet.get("from"),
        "rssi": rssi if type(rssi) in (int, float) and abs(rssi) < 1000 else None,
        "snr": snr if type(snr) in (int, float) and abs(snr) < 1000 else None,
    }


def extract_mc_rx_log(payload: Any) -> Tuple[Optional[bytes], Optional[float], Optional[float]]:
    """Extract raw LoRa bytes + optional RSSI/SNR from a MeshCore RX_LOG_DATA payload."""
    rssi = None
    snr = None
    raw_field = None
    if isinstance(payload, dict):
        raw_field = payload.get("payload") or payload.get("raw_hex") or payload.get("raw")
        r = payload.get("rssi", payload.get("last_rssi"))
        s = payload.get("snr", payload.get("last_snr"))
        if type(r) in (int, float) and abs(r) < 1000:
            rssi = float(r)
        if type(s) in (int, float) and abs(s) < 1000:
            snr = float(s)
    elif isinstance(payload, (bytes, bytearray, str)):
        raw_field = payload

    if isinstance(raw_field, (bytes, bytearray)):
        return bytes(raw_field), rssi, snr
    if isinstance(raw_field, str):
        cleaned = raw_field.strip().replace(" ", "").replace("\n", "").replace("\r", "")
        if len(cleaned) >= 6 and len(cleaned) % 2 == 0:
            try:
                return bytes.fromhex(cleaned), rssi, snr
            except ValueError:
                return None, rssi, snr
    return None, rssi, snr


def decode_mc_grp_txt(raw: bytes, psk: bytes) -> Optional[dict]:
    """Authenticate and decrypt a raw MeshCore GRP_TXT LoRa packet using a 16-byte PSK."""
    if not raw or len(raw) < 22 or not psk or len(psk) < 16:
        return None
    hdr = raw[0]
    route_type = hdr & 0x03
    payload_type = (hdr >> 2) & 0x0F
    if payload_type != 5:  # GRP_TXT
        return None

    path_field = raw[1]
    hash_size = ((path_field >> 6) & 0x03) + 1
    hops = path_field & 0x3F
    off = 2 + hops * hash_size
    if route_type in (0, 3):  # transport codes present
        off += 4
    if off + 3 + 16 > len(raw):
        return None

    body = raw[off:]
    ch_hash = body[0]
    expected_hash = hashlib.sha256(psk[:16]).digest()[0]
    if ch_hash != expected_hash:
        return None

    cipher_mac = body[1:3]
    ciphertext = body[3:]
    if len(ciphertext) < 16 or len(ciphertext) % 16 != 0:
        return None

    expected_mac = hmac.new(psk[:16], ciphertext, hashlib.sha256).digest()[:2]
    if not hmac.compare_digest(cipher_mac, expected_mac):
        return None

    plain = _aes_ecb_decrypt(psk[:16], ciphertext)
    if not plain or len(plain) < 6:
        return None

    ts = struct.unpack_from("<I", plain, 0)[0]
    flags = plain[4]
    text_bytes = plain[5:].split(b"\x00", 1)[0]
    text = text_bytes.decode("utf-8", errors="replace").strip()
    if not text:
        return None

    return {
        "route_type": route_type,
        "hops": hops,
        "channel_hash": ch_hash,
        "timestamp": ts,
        "flags": flags,
        "text": text,
    }


def build_mc_grp_txt_frame(
    text: str, psk: bytes, *, hops: int = 1, timestamp: Optional[int] = None, route_type: int = 1
) -> bytes:
    """Build a valid MeshCore GRP_TXT raw frame (used by unit tests and simulators)."""
    ts = int(time.time() if timestamp is None else timestamp)
    plain = struct.pack("<IB", ts, 0) + text.encode("utf-8")
    pad = (-len(plain)) % 16
    if pad:
        plain += b"\x00" * pad
    ct = _aes_ecb_encrypt(psk[:16], plain)
    if ct is None:
        raise RuntimeError("AES-128-ECB backend unavailable")
    ch_hash = hashlib.sha256(psk[:16]).digest()[0]
    mac = hmac.new(psk[:16], ct, hashlib.sha256).digest()[:2]
    hdr = ((5 & 0x0F) << 2) | (route_type & 0x03)
    path = bytes(range(0xA1, 0xA1 + hops))
    return bytes([hdr, hops]) + path + bytes([ch_hash]) + mac + ct


def _rf_suffix(rssi: Optional[float], snr: Optional[float]) -> str:
    parts = []
    if type(rssi) in (int, float):
        parts.append(f"{rssi:.0f} dBm")
    if type(snr) in (int, float):
        parts.append(f"SNR {snr:+.1f} dB")
    return (" · " + " / ".join(parts)) if parts else ""


def _mc_text_matches(sent_text: str, decoded_text: str) -> bool:
    if decoded_text == sent_text:
        return True
    # MeshCore prepends "<NodeName>: " to channel broadcasts.
    if ": " in decoded_text:
        _, body = decoded_text.split(": ", 1)
        if body == sent_text:
            return True
    return False


class DeliveryTracker:
    """Thread-safe tracker (caller holds Nexus.lock) for MT/MC over-the-air confirmation."""

    def __init__(self, maxlen: int = 120):
        self._seq = 0
        self._order: deque[int] = deque(maxlen=maxlen)
        self._records: Dict[int, dict] = {}
        self._by_mt_packet: Dict[int, int] = {}

    def register(
        self,
        protocol: str,
        text: str,
        *,
        packet_id: Optional[int] = None,
        channel: Optional[int] = None,
        simulated: bool = False,
        now: Optional[float] = None,
    ) -> int:
        t = time.monotonic() if now is None else now
        self._seq += 1
        tx_id = self._seq
        if simulated:
            status = "simulated"
            detail = "Simulated · no RF"
        elif protocol == "MT" and not packet_id:
            status = "submitted"
            detail = "Submitted · awaiting MT mesh echo"
        elif protocol == "MT":
            status = "submitted"
            detail = "Submitted · waiting for MT implicit ACK"
        else:
            status = "submitted"
            detail = "Submitted · waiting for MC repeater echo"

        rec = {
            "tx_id": tx_id,
            "protocol": protocol,
            "text": text,
            "channel": channel,
            "packet_id": int(packet_id) if packet_id else None,
            "status": status,
            "detail": detail,
            "repeats": 0,
            "hops": None,
            "rssi": None,
            "snr": None,
            "rf_verified": False,
            "rf_board": None,
            "created_mono": t,
            "updated_at": time.strftime("%H:%M:%S"),
        }
        if len(self._order) == self._order.maxlen:
            evicted = self._order[0]
            old = self._records.pop(evicted, None)
            if old and old.get("packet_id") in self._by_mt_packet:
                if self._by_mt_packet[old["packet_id"]] == evicted:
                    del self._by_mt_packet[old["packet_id"]]
        self._order.append(tx_id)
        self._records[tx_id] = rec
        if protocol == "MT" and rec["packet_id"]:
            self._by_mt_packet[rec["packet_id"]] = tx_id
        return tx_id

    def handle_mt_routing(
        self, ack_info: Optional[dict], now: Optional[float] = None
    ) -> Tuple[Optional[dict], bool]:
        if not ack_info:
            return None, False
        req_id = ack_info.get("request_id")
        tx_id = self._by_mt_packet.get(req_id)
        if tx_id is None:
            return None, False
        rec = self._records.get(tx_id)
        if not rec or rec["status"] == "confirmed":
            return rec, False

        rssi = ack_info.get("rssi")
        snr = ack_info.get("snr")
        rec["rssi"] = rssi if rssi is not None else rec["rssi"]
        rec["snr"] = snr if snr is not None else rec["snr"]
        rec["updated_at"] = time.strftime("%H:%M:%S")
        if ack_info.get("is_ack"):
            rec["status"] = "confirmed"
            rec["repeats"] = max(1, rec["repeats"] + 1)
            rec["detail"] = "Implicit ACK (heard by MT mesh)" + _rf_suffix(rssi, snr)
            return rec, True

        reason = ack_info.get("error_reason") or "NAK"
        if reason == "MAX_RETRANSMIT":
            rec["status"] = "failed"
            rec["detail"] = "No MT mesh echo (MAX_RETRANSMIT)"
        else:
            rec["status"] = "failed"
            rec["detail"] = f"MT NAK ({reason})"
        return rec, True

    def handle_mc_rx_log(
        self, payload: Any, psk: Optional[bytes], now: Optional[float] = None
    ) -> Tuple[Optional[dict], bool]:
        if not psk:
            return None, False
        raw, rssi, snr = extract_mc_rx_log(payload)
        if not raw:
            return None, False
        decoded = decode_mc_grp_txt(raw, psk)
        if not decoded or decoded["hops"] < 1:
            return None, False

        t = time.monotonic() if now is None else now
        # Search newest MC transmissions within the last 60 seconds.
        for tx_id in reversed(self._order):
            rec = self._records.get(tx_id)
            if not rec or rec["protocol"] != "MC" or rec["status"] == "simulated":
                continue
            if t - rec["created_mono"] > 60.0:
                break
            if not _mc_text_matches(rec["text"], decoded["text"]):
                continue
            first = rec["status"] != "confirmed"
            rec["status"] = "confirmed"
            rec["repeats"] += 1
            rec["hops"] = decoded["hops"]
            if rssi is not None:
                rec["rssi"] = rssi
            if snr is not None:
                rec["snr"] = snr
            rec["updated_at"] = time.strftime("%H:%M:%S")
            hop_lbl = "1 hop" if decoded["hops"] == 1 else f"{decoded['hops']} hops"
            rec["detail"] = (
                f"Repeater echo ({rec['repeats']}x · {hop_lbl})"
                + _rf_suffix(rec["rssi"], rec["snr"])
            )
            return rec, first
        return None, False

    def handle_rf_verifier(
        self,
        parsed_event: Optional[dict],
        mc_psk: Optional[bytes] = None,
        now: Optional[float] = None,
    ) -> Tuple[Optional[dict], bool]:
        """Match an independent Nexus GO receiver RF capture against recent TX records."""
        if not isinstance(parsed_event, dict) or parsed_event.get("event") != "rx":
            return None, False
        decoded = parsed_event.get("decoded")
        if not isinstance(decoded, dict):
            return None, False
        network = decoded.get("network")
        rssi = parsed_event.get("rssi")
        snr = parsed_event.get("snr")
        rssi_f = float(rssi) if type(rssi) in (int, float) and abs(rssi) < 1000 else None
        snr_f = float(snr) if type(snr) in (int, float) and abs(snr) < 1000 else None
        board = str(parsed_event.get("board") or "Nexus GO").strip()
        t = time.monotonic() if now is None else now

        matched = None
        if network == "meshtastic":
            pkt_id = decoded.get("packet_id")
            if pkt_id:
                tx_id = self._by_mt_packet.get(int(pkt_id))
                if tx_id is not None:
                    cand = self._records.get(tx_id)
                    if cand and cand["status"] != "simulated" and t - cand["created_mono"] <= 60.0:
                        matched = cand
            if matched is None and decoded.get("text"):
                dec_text = str(decoded["text"])
                for tx_id in reversed(self._order):
                    cand = self._records.get(tx_id)
                    if not cand or cand["protocol"] != "MT" or cand["status"] == "simulated":
                        continue
                    if t - cand["created_mono"] > 20.0:
                        break
                    if cand["text"] == dec_text:
                        matched = cand
                        break
        elif network == "meshcore" and decoded.get("payload_type") == "GRP_TXT":
            raw_hex = parsed_event.get("hex")
            psk = mc_psk or (MC_PUBLIC_PSK if decoded.get("is_public_channel") else None)
            if isinstance(raw_hex, str) and psk:
                try:
                    raw_bytes = bytes.fromhex(raw_hex)
                except ValueError:
                    raw_bytes = b""
                mc_dec = decode_mc_grp_txt(raw_bytes, psk) if raw_bytes else None
                if mc_dec:
                    for tx_id in reversed(self._order):
                        cand = self._records.get(tx_id)
                        if not cand or cand["protocol"] != "MC" or cand["status"] == "simulated":
                            continue
                        if t - cand["created_mono"] > 25.0:
                            break
                        if _mc_text_matches(cand["text"], mc_dec["text"]):
                            matched = cand
                            break

        if matched is None:
            return None, False

        first = not matched["rf_verified"]
        matched["rf_verified"] = True
        matched["rf_board"] = board
        if rssi_f is not None:
            matched["rssi"] = rssi_f
        if snr_f is not None:
            matched["snr"] = snr_f
        matched["updated_at"] = time.strftime("%H:%M:%S")
        if matched["status"] in ("submitted", "unconfirmed"):
            matched["status"] = "rf_verified"
            matched["detail"] = f"RF verified on air ({board})" + _rf_suffix(rssi_f, snr_f)
        elif matched["status"] == "confirmed" and "RF verified" not in matched["detail"]:
            matched["detail"] += f" · RF verified ({board})"
        return matched, first

    def expire(self, now: Optional[float] = None) -> int:
        t = time.monotonic() if now is None else now
        changed = 0
        for tx_id in self._order:
            rec = self._records.get(tx_id)
            if not rec or rec["status"] != "submitted":
                continue
            limit = MT_CONFIRM_TIMEOUT_S if rec["protocol"] == "MT" else MC_CONFIRM_TIMEOUT_S
            if t - rec["created_mono"] >= limit:
                rec["status"] = "unconfirmed"
                rec["detail"] = (
                    "Unconfirmed (no MT mesh echo)"
                    if rec["protocol"] == "MT"
                    else "Unconfirmed (no MC repeater echo)"
                )
                rec["updated_at"] = time.strftime("%H:%M:%S")
                changed += 1
        return changed

    def snapshot(self) -> Tuple[Dict[str, dict], Dict[str, int]]:
        counts = {
            "confirmed": 0,
            "rf_verified": 0,
            "pending": 0,
            "unconfirmed": 0,
            "failed": 0,
            "simulated": 0,
        }
        out: Dict[str, dict] = {}
        for tx_id in self._order:
            rec = self._records.get(tx_id)
            if not rec:
                continue
            st = rec["status"]
            if st == "submitted":
                counts["pending"] += 1
            elif st in counts:
                counts[st] += 1
            out[str(tx_id)] = {
                "tx_id": rec["tx_id"],
                "protocol": rec["protocol"],
                "status": st,
                "detail": rec["detail"],
                "repeats": rec["repeats"],
                "hops": rec["hops"],
                "rssi": rec["rssi"],
                "snr": rec["snr"],
                "rf_verified": rec["rf_verified"],
                "rf_board": rec["rf_board"],
                "updated_at": rec["updated_at"],
            }
        return out, counts
