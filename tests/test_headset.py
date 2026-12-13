from buff import headset

CARDS = """ 0 [NVidia         ]: HDA-Intel - HDA NVidia
                      HDA NVidia at 0xde080000 irq 163
 5 [USB            ]: USB-Audio - SCUF Envision Pro Wireless USB
                      Scuf Gaming SCUF Envision Pro Wireless USB at usb-0000:31:00.3-4.4.4
12 [V2             ]: USB-Audio - SCUF Envision Pro Controller V2
                      Scuf Gaming SCUF Envision Pro Controller V2 at usb-0000:15:00.0-10.3
"""


def test_finds_scuf_headsets_only():
    assert headset.cards(CARDS) == [5, 12]


def test_switching_on_and_off(tmp_path, monkeypatch):
    monkeypatch.setattr(headset, "RULE_PATH", tmp_path / "wp" / "90-buff.conf")
    calls = []
    monkeypatch.setattr(headset, "_restart_audio", lambda: calls.append("restart"))
    monkeypatch.setattr(headset, "set_full", lambda: calls.append("full") or [])
    headset.enable()
    assert headset.enabled() and "use-acp = false" in headset.RULE_PATH.read_text()
    headset.disable()
    assert not headset.enabled() and calls == ["full", "restart", "restart"]
