"""Phase 5 — BMS DID sweep + signal decoding (no hardware; fake ELM session)."""
import asyncio

from fiskeretta import bms_signals, uds


class FakeSession:
    """Stands in for an ElmSession: returns a canned reply per command."""
    def __init__(self, replies):
        self.replies = replies
        self.sent = []

    async def send(self, command, timeout=5.0):
        self.sent.append(command)
        return self.replies.get(command, "")


def test_sweep_collects_only_positive_responses():
    replies = {
        "22F190": "62 F1 90 56 43 46 31",   # positive, 4 data bytes
        "22F191": "7F 22 31",               # negative response -> skip
        "22F192": "NO DATA",                # adapter/no-data -> skip
    }
    s = FakeSession(replies)
    rows = asyncio.run(uds.sweep_dids(s, 0x7E1, 0x7E9, [0xF190, 0xF191, 0xF192]))
    assert len(rows) == 1
    assert rows[0] == {"did": "F190", "length": 4, "raw": "56434631"}
    # addressing was configured up front
    assert "ATSH7E1" in s.sent


def test_sweep_rejects_did_echo_mismatch():
    # positive service byte but the wrong DID echoed back -> not a match
    s = FakeSession({"22F190": "62 F1 91 00 00"})
    rows = asyncio.run(uds.sweep_dids(s, 0x7E1, 0x7E9, [0xF190]))
    assert rows == []


def test_sweep_progress_reports_each_did():
    calls = []
    s = FakeSession({})
    asyncio.run(uds.sweep_dids(s, 0x7E1, 0x7E9, [0x0001, 0x0002],
                               progress=lambda done, total, did: calls.append((done, total))))
    assert calls == [(1, 2), (2, 2)]


def test_sweep_skips_out_of_range_dids():
    # 0xFFFF is the largest valid DID; 0x10000 must be skipped (not sent), else it
    # would build a malformed 5-hex 22xxxxx request.
    s = FakeSession({"22FFFF": "62 FF FF 01"})
    rows = asyncio.run(uds.sweep_dids(s, 0x7E1, 0x7E9, [0xFFFF, 0x10000]))
    assert [r["did"] for r in rows] == ["FFFF"]
    assert not any(c.startswith("2210000") for c in s.sent)


def test_decode_known_identification_did():
    d = bms_signals.decode(0xF190, b"VCF1EBU24PG007970")
    assert d == {"name": "VIN", "value": "VCF1EBU24PG007970", "unit": None}


def test_decode_unknown_did_returns_none():
    assert bms_signals.decode(0x1234, b"\x01\x02") is None


def test_decode_hex_wrapper():
    assert bms_signals.decode_hex("F190", "564346")["value"] == "VCF"
    assert bms_signals.decode_hex("9999", "00") is None


def test_battery_holds_only_calibrated_signals():
    # BATTERY is for dash-calibrated signals; unverified ones stay in CANDIDATES.
    assert 0x2050 in bms_signals.BATTERY  # SoC, calibrated 2026-06-16
    assert all("unverified" not in name.lower()
               for name, _d, _u in bms_signals.BATTERY.values())


def test_soc_decodes_percent():
    # BMS 0x2050, raw 0x0392 = 914 -> 91.4 %
    d = bms_signals.decode(0x2050, b"\x03\x92")
    assert d == {"name": "HV State of Charge", "value": 91.4, "unit": "%"}


def test_candidate_aux_and_odometer():
    assert bms_signals.decode(0xEFF9, b"\x34\xBC")["value"] == 13.5      # 13500 / 1000 V
    assert bms_signals.decode(0x3409, b"\x00\x22\xA1\xCC")["value"] == 22696.4  # / 100 km


def test_candidate_short_data_returns_none():
    assert bms_signals.decode(0x2050, b"\x03") is None        # needs 2 bytes
    assert bms_signals.decode(0x3409, b"\x00\x22") is None     # needs 4 bytes


def test_candidates_are_flagged_unverified():
    # guard: every candidate must advertise that its scaling is uncalibrated,
    # so nothing gets promoted into BATTERY without dropping the marker.
    for name, _dec, _unit in bms_signals.CANDIDATES.values():
        assert "unverified" in name.lower()


def test_read_soc_one_shot():
    s = FakeSession({"222050": "62 20 50 03 92"})
    assert asyncio.run(uds.read_soc(s)) == 91.4
    assert "ATSH7E1" in s.sent  # addressed the BMS


def test_read_soc_no_answer_returns_none():
    assert asyncio.run(uds.read_soc(FakeSession({}))) is None


def test_pack_voltage_decodes():
    d = bms_signals.decode(0x2003, bytes.fromhex("101538FFFFFF"))
    assert d == {"name": "HV Pack voltage", "value": 411.7, "unit": "V"}


def test_read_battery_panel():
    # only some panel DIDs answer; the rest are skipped cleanly.
    s = FakeSession({
        "222050": "62 20 50 03 20",              # SoC 80.0%
        "222003": "62 20 03 10 15 38 FF FF FF",  # pack 411.7 V (leading u16)
        "222089": "62 20 89 08 B9",              # temp 22.3 C
        "222094": "62 20 94 08 C3",              # temp 22.4 C
        "222107": "62 21 07 10 19",              # cell 4121 mV
        "222138": "62 21 38 0F B7",              # cell 4023 mV
        "222137": "62 21 37 00 35",              # glitch: 53 mV — must be dropped
    })
    b = asyncio.run(uds.read_battery(s))
    assert b["soc"] == 80.0
    assert b["pack_v"] == 411.7
    # 53 mV is out of the plausible cell range → excluded, so min stays 4023.
    assert (b["cell_max_mv"], b["cell_min_mv"], b["cell_spread_mv"]) == (4121, 4023, 98)
    assert (b["temp_max_c"], b["temp_min_c"]) == (22.4, 22.3)
