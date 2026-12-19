"""Deterministic heavy use. All output devices are in-memory fakes."""
import os
import random

from buff import driver, extras, quickmenu, report, tuning
from test_driver import FakeUI, VirtualKeyboard, VirtualPad, _session_with, msg, run_players


def test_menu_loses_only_supported_action(monkeypatch, tmp_path):
    monkeypatch.setattr(quickmenu.Menu, "read_sound", lambda self: None)
    menu = quickmenu.Menu(tmp_path / "menu", player=1)
    menu.look.menu_hidden = list(quickmenu.PAGES["main"])
    menu.note = {"can": {"buttons": ["A"], "features": []}}
    menu.press("down")
    assert menu.ROWS and 0 <= menu.row < len(menu.ROWS)


def test_excessive_play(monkeypatch):
    rng = random.Random(94721)
    keys = driver.SharedKeys(VirtualKeyboard(FakeUI()))
    mouse = extras.VirtualMouse(FakeUI())
    slots = {}
    monkeypatch.setattr(driver, "set_desktop", lambda *_: None)
    monkeypatch.setattr(driver, "menu_page", lambda *_: "main")
    monkeypatch.setattr(driver, "_global", lambda *_: 0)
    cfg = tuning.Config()
    for n in range(1, 5):
        sl = slots[n] = driver.Slot(n, VirtualPad(FakeUI()), driver.Mixer())
        sl.binding = str(n)
        se = sl.session = _session_with(cfg)
        se.player_no, se.pad, se.kbd, se.mouse = n, sl.pad, keys.view(n), mouse.view(n)
        se.apply_lights = lambda: None
        se.send_overlay = lambda *_: True
    total = int(os.environ.get("BUFF_STRESS_FRAMES", 4000))
    for i in range(total):
        now = i * .001
        n = i % 4 + 1
        sl = slots[n]
        se = sl.session
        if i % 61 == 0:
            se.change_config(tuning.Config(kbm=rng.choice([True, False]), flick=rng.choice([True, False]),
                buttons={"G2": "key:F5", "G3": "macro:1"}, macros={"1": "A 60, key:F4 50"},
                hold={"G2": "B"}, double={"G2": "X"}, toggle=["LS"], turbo=["Y"],
                deadzone=rng.random() * .4, outer=.55 + rng.random() * .45))
        axis = lambda: rng.choice([-32768, 32767, 0, rng.randrange(-32768, 32768)])
        se.state = report.parse(msg(axis(), axis(), axis(), axis(), rng.randrange(1024),
                                    rng.randrange(1024), rng.randrange(16), rng.getrandbits(16)))
        se.state.pressed.update(rng.sample(["G2", "G3", "LS", "A", "DUP"], rng.randrange(6)))
        if i % 113 == 0:
            se.toggle_menu(se.state, now, "test")
        se.render(now)
        assert all(-32768 <= v <= 32767 for v in sl.pad.sent.values())
        if getattr(se, "menu_open", False):
            assert not any(sl.pad.sent.values()) and not keys.held.get(n)
        if i % 157 == 0:
            target = n % 4 + 1
            request = target, sl.binding, slots[target].binding
            args = slots, n, request, keys, mouse, cfg, False
            assert driver.assign_player(*args)
            assert not driver.assign_player(*args)
            assert len({id(s.session) for s in slots.values()}) == 4
            for player in (n, target):
                assert slots[player].session.player_no == player
                assert not any(slots[player].pad.sent.values())
        sl.pad.ui.events.clear()
        keys.kbd.ui.events.clear()
        mouse.ui.events.clear()
    for sl in slots.values():
        se = sl.session
        se.menu_close()
        se.state = report.State()
        for dt in (.01, .3, .6, 1, 2):
            se.render(now + dt)
        assert not se.tap_hold().busy
        se.change_config(cfg)
        se.render(now + 3)
        assert not any(sl.pad.sent.values())
    assert not keys.kbd.down and not any(mouse._held.values())


def test_repeat_unplug(monkeypatch):
    schedule = {}
    cycles = int(os.environ.get("BUFF_STRESS_CYCLES", 10))
    monkeypatch.setattr(driver.audio, "background", lambda *_: None)
    monkeypatch.setattr(driver.pins, "controller_key", lambda node, model: model + "@" + node[-1])
    for i in range(cycles):
        for offset, name in enumerate("BCD"):
            step = i * 16 + offset + 2
            schedule[step] = [("add", "/dev/hidraw" + name)]
            schedule[step + 7] = [("remove", "/dev/hidraw" + name)]
    stop = cycles * 16 + 3
    seen, made, _, first, pads = run_players(monkeypatch, schedule, stop - 1, stop)
    assert seen.count({1, 2, 3, 4}) >= cycles and seen[-1] == {1}
    assert made["/dev/hidrawA"].pad is first


def test_open_overlay_with_a_tap_queued():
    se = _session_with(tuning.Config(buttons={"G2": "A"}, double={"G2": "B"}))
    se.send_overlay = lambda *_: True
    se.apply_lights = lambda: None
    se.pad, se.kbd = VirtualPad(FakeUI()), None
    se.state = report.State(pressed={"G2"})
    se.render(0)
    se.state = report.State()
    se.render(.02)
    se.menu_try_open(se.state, .03)
    se.menu_close()
    se.render(2)
    assert not any(se.pad.sent.values())


def test_rapid_menu_changes(tmp_path, monkeypatch):
    monkeypatch.setattr(quickmenu.Menu, "read_sound", lambda self: None)
    menu = quickmenu.Menu(tmp_path / "menu", player=1)
    rng = random.Random(109)
    for i in range(int(os.environ.get("BUFF_MENU_CHANGES", 250))):
        menu.note = {"can": {"buttons": ["A"], "features": rng.choice([["rumble"], [], ["headset"]])}}
        menu.look.menu_hidden = rng.sample(quickmenu.PAGES["main"], rng.randrange(len(quickmenu.PAGES["main"]) + 1))
        menu.go(rng.choice(list(quickmenu.PAGES)))
        assert 0 <= menu.row < len(menu.ROWS)
        for _ in range(3):
            menu.press(rng.choice(["up", "down", "b"]))
            assert 0 <= menu.row < len(menu.ROWS)


def test_high_handles():
    import resource
    import fcntl
    if resource.getrlimit(resource.RLIMIT_NOFILE)[0] <= 1024:
        import pytest
        pytest.skip("high descriptors unavailable")
    r, w = os.pipe()
    try:
        high = fcntl.fcntl(r, fcntl.F_DUPFD_CLOEXEC, 1024)
        try:
            assert not driver.readable([high], 0)
            os.write(w, b"1")
            assert driver.readable([high], .01) == [high]
        finally:
            os.close(high)
    finally:
        os.close(r)
        os.close(w)


def test_mash_soundboard(monkeypatch):
    from buff import micfilter, audio
    queued = []
    monkeypatch.setattr(audio, "background", queued.append)
    for _ in range(10000):
        micfilter.play_async(lambda: None)
    assert len(queued) == 4
    for run in queued:
        run()
    assert micfilter.play_async(lambda: None)
    queued[-1]()
