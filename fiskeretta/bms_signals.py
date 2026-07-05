"""
Named decoders for UDS DIDs surfaced by the BMS / live-data sweep.

The high-value EV-owner signals (HV SoC, SoH, cell-voltage spread, pack/motor
temps, isolation resistance, DC-DC, 12 V) live in Fisker-specific DIDs that are
NOT publicly documented — the OBDb signal set is an empty stub. They must be
discovered with the DID sweep and calibrated against the dashboard before a
formula goes here (the same method used to lock the odometer DID).

Until then this only decodes the standard ISO 14229 identification block, so the
sweep table shows friendly values for the DIDs we already understand. Add battery
signals to BATTERY (with a calibrated decoder) as each is confirmed.
"""

from typing import Optional


def _ascii(data: bytes) -> str:
    return "".join(c for c in data.decode("ascii", errors="ignore") if c.isprintable()).strip()


def _scaled_u16(divisor: float, ndigits: int = 1):
    """Decode the first 2 bytes as a big-endian unsigned int / divisor."""
    def dec(d: bytes):
        if len(d) < 2:
            raise ValueError("need 2 bytes")
        return round(int.from_bytes(d[:2], "big") / divisor, ndigits)
    return dec


def _scaled_u32(divisor: float, ndigits: int = 1):
    def dec(d: bytes):
        if len(d) < 4:
            raise ValueError("need 4 bytes")
        return round(int.from_bytes(d[:4], "big") / divisor, ndigits)
    return dec


# Confirmed, calibrated signals: did -> (name, decoder, unit).
IDENTIFICATION = {
    0xF190: ("VIN", _ascii, None),
    0xF187: ("Spare part number", _ascii, None),
    0xF197: ("System name", _ascii, None),
    0xF188: ("Software version", _ascii, None),
    0xF191: ("Hardware version", _ascii, None),
    0xF18C: ("Serial number", _ascii, None),
}

# Battery / live-data signals: confirmed DID + scaling, calibrated against THIS
# car's dashboard. Promote a CANDIDATE here (dropping the "(unverified)" suffix)
# once its value has been confirmed on the car.
#   0x2050 SoC:  calibrated 2026-06-16 — read 0x034B (843) → 84.3 %, matched the dash.
#   0x2003 pack: confirmed 2026-07-05 — 418.1/416.0/411.7 V at 84.3/82.8/80.0 % SoC,
#                a straight ~1.5 V/% line, and below every per-cell reading → pack, not cell.
BATTERY = {
    0x2050: ("HV State of Charge", _scaled_u16(10), "%"),    # BMS 0x7E1
    0x2003: ("HV Pack voltage", _scaled_u16(10), "V"),       # leading u16 ×0.1 V
}

# Candidate signals lifted from a third-party Ocean tool ("UNFISKERED GO"): the
# DID + scaling come from a working tool but have NOT been calibrated against this
# car yet. Names carry "(unverified)" so the sweep table flags them — the on-car
# step is to read the DID and confirm the value matches the dashboard, then move it
# into BATTERY. See ~/wiki/fisker and the ocean-bms-did-sources note.
CANDIDATES = {
    0xEFF9: ("12 V auxiliary (unverified)", _scaled_u16(1000), "V"),       # global env DID
    0x3409: ("Odometer (unverified)", _scaled_u32(100), "km"),            # BCM 0x7C1
}

KNOWN = {**IDENTIFICATION, **BATTERY, **CANDIDATES}


def decode(did: int, data: bytes) -> Optional[dict]:
    """Friendly decode for a known DID, else None. `data` is the bytes after the
    2-byte DID tag (what sweep_dids returns as `raw`)."""
    entry = KNOWN.get(did)
    if not entry:
        return None
    name, decoder, unit = entry
    try:
        value = decoder(data)
    except Exception:
        return None
    return {"name": name, "value": value, "unit": unit}


def decode_hex(did_hex: str, raw_hex: str) -> Optional[dict]:
    """Convenience wrapper taking the hex strings sweep_dids produces."""
    try:
        return decode(int(did_hex, 16), bytes.fromhex(raw_hex))
    except (ValueError, TypeError):
        return None
