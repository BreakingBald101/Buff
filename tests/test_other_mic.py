"""A mic other than the controller's: picked in the app, used by the voice changer, and a
Bluetooth one woken only while somebody's chat listens."""

import os
import types

import pytest

from buff import audio, driver, micfilter, tuning

SCUF, RIG, CAM = audio.SOURCE_PREFIX + "pad-00.mono", "bluez_input.02:00:00:00:00:01", "alsa_input.usb-cam"


@pytest.fixture
def mics(monkeypatch, tmp_path):
    here = [SCUF, RIG, CAM, micfilter.NODE, "speakers.monitor"]
    monkeypatch.setattr(audio, "MIC_CHOICE", tmp_path / "mic.json")
    monkeypatch.setattr(audio, "_names", lambda kind: list(here) if kind == "sources" else [micfilter.MIX])
    outputs = []
    monkeypatch.setattr(audio, "_list", lambda kind: outputs if kind == "source-outputs" else [
        {"name": n, "index": i, "description": n.split(".")[0]} for i, n in enumerate(here)])
    return types.SimpleNamespace(here=here, outputs=outputs)


def test_the_picked_mic_is_used_while_its_there(mics):
    assert audio.source() == SCUF
    audio.choose_mic(RIG, "RIG 600")
    assert audio.source() == RIG and audio.chosen_mic() == (RIG, "RIG 600")
    mics.here.remove(RIG)  # switched off: the controller's
    assert audio.source() == SCUF
    audio.MIC_CHOICE.write_text('{"name": 5}')  # damaged
    assert audio.source() == SCUF
    audio.choose_mic(None)
    assert not audio.MIC_CHOICE.exists()


def test_buffs_own_and_monitors_are_not_offered(mics):
    assert [n for n, _ in audio.other_mics()] == [RIG, CAM]


def test_the_chain_moves_to_the_picked_mic(mics, monkeypatch, tmp_path):
    monkeypatch.setattr(micfilter, "CONF", tmp_path / "mic.conf")
    monkeypatch.setattr(micfilter, "running", lambda: True)
    started = []
    monkeypatch.setattr(driver, "apply_mic_filter", lambda cfg, repair: started.append(audio.source()))
    cfg, job = tuning.Config(chat_mic=True, sidetone=0), object()
    session = types.SimpleNamespace(cfg=cfg, monitor_job=job, sound_lead=lambda: True)
    micfilter.CONF.write_text(micfilter.config(SCUF, False))
    driver.recover_mic(session, job)
    assert started == []  # on the right one already
    assert micfilter.current(False, mic=SCUF) and not micfilter.current(False, mic=RIG)
    audio.choose_mic(RIG)
    driver.recover_mic(session, job)
    assert started == [RIG]


def test_a_bluetooth_mic_is_awake_only_while_a_chat_listens(mics, monkeypatch):
    held = []
    monkeypatch.setattr(driver, "recover_mic", lambda *a: None)
    monkeypatch.setattr(micfilter, "running", lambda: True)
    monkeypatch.setattr(audio, "keep_awake", held.append)
    chat = {"source": mics.here.index(micfilter.NODE), "properties": {"media.name": "recStream"}}
    own = {"source": chat["source"], "properties": {"media.name": audio.SOFT}}
    audio.choose_mic(RIG)
    for outputs in ([], [own], [own, chat], [own]):
        mics.outputs[:] = outputs
        driver.look_after_mic(None, None)
    audio.choose_mic(CAM)  # (no need for any other kind)
    mics.outputs[:] = [chat]
    driver.look_after_mic(None, None)
    assert held == [None, None, RIG, None, None]


def test_keeping_awake_starts_once_and_ends(monkeypatch):
    ran = []

    class Proc:
        def __init__(self, args, **_k):
            self.ended = None
            ran.append(self)

        def poll(self): return self.ended
        def terminate(self): self.ended = 0
        def wait(self, timeout): return 0
    monkeypatch.setattr(audio.subprocess, "Popen", Proc)
    audio.keep_awake(RIG)
    audio.keep_awake(RIG)
    assert len(ran) == 1
    ran[0].ended = 1  # it died: started again
    audio.keep_awake(RIG)
    audio.keep_awake(None)
    assert len(ran) == 2 and ran[1].ended == 0 and audio._WAKER["proc"] is None


def test_no_delayed_own_voice_over_bluetooth(mics, monkeypatch):
    ran = []
    monkeypatch.setattr(audio, "stop_soft_sidetone", lambda: None)
    monkeypatch.setattr(audio, "_run", lambda *a: ran.append(a))
    audio.choose_mic(RIG)
    assert not audio.start_soft_sidetone(20, micfilter.NODE) and ran == []


def test_what_wakes_the_look():
    assert audio.concerns_mics("Event 'new' on source-output #12")
    assert audio.concerns_mics("Event 'remove' on source #12")
    assert not audio.concerns_mics("Event 'change' on source #12")  # a level change
    assert not audio.concerns_mics("Event 'new' on sink-input #12")


def test_it_stays_out_of_backups(mics):
    from buff import backup
    assert not backup.KEEP.fullmatch("mic.json")


def test_picking_it_in_the_app(mics, monkeypatch):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from buff import ui
    app = QApplication.instance() or QApplication([])
    box = ui.AudioLive()
    box.list_mics()
    assert [box.which.itemData(i) for i in range(box.which.count())] == [None, RIG, CAM]
    box.which.setCurrentIndex(1)
    box.pick_mic(1)
    assert audio.chosen_mic() == (RIG, "bluez_input")
    mics.here.remove(RIG)
    box.list_mics()
    assert box.which.currentText() == "bluez_input (not connected)"
    box.which.setCurrentIndex(0)
    box.pick_mic(0)
    assert audio.chosen_mic()[0] is None
    del app


def test_the_meter_is_never_moved_or_taken_for_a_chat(mics, monkeypatch):
    """Moved onto Buff Mic, the app's meter fell onto a Bluetooth mic when the controller
    went off, and held that headset in call mode: its dongle's mic then sent silence."""
    ran = []
    monkeypatch.setattr(audio.subprocess, "Popen", lambda args, **_k: ran.append(args))
    audio.level_meter(CAM)
    assert f"--property=media.name={audio.METER}" in ran[0]
    assert "--property=node.dont-reconnect=true" in ran[0]
    mics.outputs[:] = [{"index": 7, "source": mics.here.index(CAM),
                        "properties": {"media.name": audio.METER}}]
    moves = []
    monkeypatch.setattr(audio, "_run", lambda *a: moves.append(a))
    assert audio.move_streams(CAM, micfilter.NODE, "source") == 0 and moves == []
    assert not audio.being_recorded(CAM)


def test_a_bluetooth_mic_is_measured_only_during_a_check(mics, monkeypatch):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from buff import ui
    app = QApplication.instance() or QApplication([])
    opened = []
    monkeypatch.setattr(audio, "level_meter", opened.append)
    monkeypatch.setattr(audio, "volume", lambda *a: 100)
    box = ui.AudioLive()
    box.mic = CAM
    box.start_meter()
    box.mic = RIG
    box.start_meter()
    assert opened == [CAM]
    box.start_check()
    assert opened == [CAM, RIG]
    stopped = []
    monkeypatch.setattr(box, "stop_meter", lambda: stopped.append(True))
    box.check["start"] -= 11
    box.check_tick()
    assert box.check is None and stopped
    del app
