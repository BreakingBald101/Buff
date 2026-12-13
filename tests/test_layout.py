import json
import random
from pathlib import Path

from buff import device, hiddesc, layout, report
from buff.hiddesc import Field, Report

FIX = Path(__file__).parent / "fixtures"
DESC = bytes.fromhex((FIX / "envision-pro-v2-receiver.hex").read_text())


def v2():
    return layout.Decoder(hiddesc.gamepad_report(DESC), layout.ENVISION_PRO_V2)


def test_description_matches_what_buff_knew():
    rep = hiddesc.gamepad_report(DESC)
    assert rep.report_id == 6 and rep.bits == 120
    assert rep.find(hiddesc.GENERIC_DESKTOP, hiddesc.RZ).offset == 48
    assert len(rep.buttons()) == 19


def test_decoder_agrees_with_the_fixed_layout_on_any_message():
    rng = random.Random(1)
    dec = v2()
    for _ in range(3000):
        msg = bytes([6]) + bytes(rng.randrange(256) for _ in range(15))
        assert vars(dec.parse(msg)) == vars(report.parse(msg))
    assert dec.parse(bytes([5]) + bytes(15)) is None


def _encode(rep: Report, values: dict) -> bytes:
    body = 0
    for f in rep.fields:
        v = values.get((f.page, f.usage), 0) & ((1 << f.size) - 1)
        body |= v << f.offset
    return bytes([rep.report_id]) + body.to_bytes((rep.bits + 7) // 8, "little")


def test_firmware_that_moves_things_still_decodes():
    """Same controls, new order: buttons first, then 8-bit sticks, then triggers."""
    GD, B = hiddesc.GENERIC_DESKTOP, hiddesc.BUTTON_PAGE
    fields = [Field(B, n, n - 1, 1, False, 0, 1) for n in range(1, 18)]
    pos = 24
    for usage in (hiddesc.X, hiddesc.Y, hiddesc.Z, hiddesc.RZ):
        fields.append(Field(GD, usage, pos, 8, False, 0, 255)); pos += 8
    for usage in (hiddesc.RX, hiddesc.RY):
        fields.append(Field(GD, usage, pos, 8, False, 0, 255)); pos += 8
    fields.append(Field(GD, hiddesc.HAT, pos, 4, False, 0, 7)); pos += 8
    rep = Report(3, hiddesc.GAMEPAD, fields, pos)
    dec = layout.Decoder(rep, layout.ENVISION_PRO_V2)
    msg = _encode(rep, {(B, 1): 1, (B, 6): 1, (GD, hiddesc.X): 255, (GD, hiddesc.Y): 128,
                        (GD, hiddesc.RY): 255, (GD, hiddesc.HAT): 2})
    st = dec.parse(msg)
    assert st.pressed == {"A", "RB", "DRIGHT"}
    assert st.lx == 32767 and abs(st.ly) < 200 and st.rt == 1023 and st.lt == 0


def test_a_learned_layout_reads_like_the_built_in_one():
    learned = layout.from_map(json.loads((FIX / "envision-pro-v2-learned.json").read_text()))
    assert learned is not None
    dec_l = layout.Decoder(hiddesc.gamepad_report(DESC), learned)
    rng = random.Random(2)
    standard = {"A", "B", "X", "Y", "LB", "RB", "VIEW", "MENU", "HOME", "LS", "RS",
                "DUP", "DDOWN", "DLEFT", "DRIGHT"}
    for _ in range(500):
        msg = bytes([6]) + bytes(rng.randrange(256) for _ in range(15))
        a, b = v2().parse(msg), dec_l.parse(msg)
        assert (a.lx, a.ly, a.rx, a.ry, a.lt, a.rt) == (b.lx, b.ly, b.rx, b.ry, b.lt, b.rt)
        assert a.pressed & standard == b.pressed & standard


def test_models_known_learned_and_unknown(tmp_path, monkeypatch):
    monkeypatch.setattr(layout, "LAYOUTS_DIR", tmp_path)
    known = device.identify("/dev/x", 0x1B1C, 0x3A08, "receiver", DESC)
    assert known.how == "known" and known.decoder and known.connection == "wireless"
    assert device.identify("/dev/x", 0x1B1C, 0x3A06, "charging", DESC) is None
    assert device.identify("/dev/x", 0x046D, 0xC21D, "someone else's pad", DESC) is None
    v1 = device.identify("/dev/x", 0x2E95, 0x434E, "SCUF PC Controller Dongle", DESC)
    assert v1.how == "unknown" and v1.decoder is None  # never taken over untaught
    future = device.identify("/dev/x", 0x1B1C, 0x3B00, "SCUF Envision Pro V3 Receiver", DESC)
    assert future.how == "unknown" and future.connection == "wireless"
    (tmp_path / "2e95-434e.json").write_text((FIX / "envision-pro-v2-learned.json").read_text())
    taught = device.identify("/dev/x", 0x2E95, 0x434E, "SCUF PC Controller Dongle", DESC)
    assert taught.how == "learned" and taught.decoder


def test_changed_firmware_is_left_alone():
    """A V2 whose description no longer has a right stick: Buff mustn't guess."""
    rep = hiddesc.gamepad_report(DESC)
    rep.fields = [f for f in rep.fields if f.usage != hiddesc.RZ]
    try:
        layout.Decoder(rep, layout.ENVISION_PRO_V2)
    except ValueError as e:
        assert "RY" in str(e)
    else:
        raise AssertionError("should refuse")


def test_headset_jack_bit():
    dec = v2()
    plugged = bytes([6]) + bytes(10) + bytes([0x80]) + bytes(4)
    out = plugged[:15] + bytes([0x80])
    assert dec.headset_in(plugged) is True
    assert dec.headset_in(out) is False
    assert dec.parse(out).pressed == set()  # not a button
    assert dec.headset_in(bytes([5]) + bytes(15)) is None
