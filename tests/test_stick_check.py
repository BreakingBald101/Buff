"""The stick check's suggestions: a dead zone from drift, Full push at from reach."""

import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from buff import ui  # noqa: E402

app = QApplication.instance() or QApplication([])


def check(worst, edge):
    d = ui.DriftCheck(QWidget())
    d.worst = worst
    d.edge = edge
    d.report()
    return d


def test_worn_stick_gets_a_lower_full_push():
    d = check({"Left": 0.004, "Right": 0.03},
              {"Left": [0.99] * 16, "Right": [0.9] * 15 + [0.86]})
    assert d.suggested == 0.04
    assert d.outer == {"Left": 1.0, "Right": 0.83}
    assert d.apply_button.isVisibleTo(d)


def test_healthy_sticks_need_nothing():
    d = check({"Left": 0.002, "Right": 0.004}, {"Left": [1.0] * 16, "Right": [1.2] * 16})
    assert d.suggested == 0.0 and d.outer == {"Left": 1.0, "Right": 1.0}
    assert not d.apply_button.isVisibleTo(d)


def test_not_rolled_round_means_no_reach_suggestion():
    d = check({"Left": 0.0, "Right": 0.0}, {"Left": [0.9] * 4 + [0.0] * 12, "Right": [0.0] * 16})
    assert d.outer == {"Left": None, "Right": None}
    assert "weren't rolled" in d.text.text()


def test_right_stick_rows_hide_when_both_sticks_share_settings():
    page = ui.SettingsPage()
    rows = page.right_rows
    page.show_config(ui.tuning.Config(right_same=True))
    assert not any(page.sticks_form.isRowVisible(w) for _, w in rows)
    page.show_config(ui.tuning.Config(right_same=False))
    assert all(page.sticks_form.isRowVisible(w) for _, w in rows)
    page.right_same.setChecked(True)
    assert not any(page.sticks_form.isRowVisible(w) for _, w in rows)


def test_presets_fill_in_the_page():
    page = ui.SettingsPage()
    page.show_config(ui.tuning.Config())
    page.trigger_preset("hair")
    page.rumble_preset("strong")
    page.paddle_preset("face")
    c = page.gather()
    assert c.hair and c.rumble == 2.5 and c.min_ms == 80
    assert c.buttons["PADDLE_R1"] == "A" and c.buttons["PADDLE_L1"] == "Y"
    for text, preset in ui.AIM_PRESETS:
        page.aim_preset(preset)
    c = page.gather()
    assert c.right_same and c.deadzone == c.r_deadzone == 0.12  # "Worn stick" came last
    page.show_config(ui.presets.starter(page.gather(), "shooter"), baseline=False)
    c = page.gather()
    assert c.hair and not c.right_same and c.r_curve == 1.6


def test_starter_dialog_lists_every_setup():
    parent = QWidget()
    d = ui.StarterDialog(parent, keep="Keep")
    assert d.list.count() == len(ui.presets.STARTERS) + 1
    d.list.setCurrentRow(2)
    d.accept()
    assert d.choice == list(ui.presets.STARTERS)[1]


def test_unchanged_settings_save_exactly():
    page = ui.SettingsPage()
    c = ui.tuning.Config(curve=1.0, min_ms=80, r_curve=1.6)
    page.show_config(c)
    g = page.gather()
    assert (g.curve, g.min_ms, g.r_curve) == (1.0, 80, 1.6)


def test_sleep_choice_greys_out_while_wired(monkeypatch):
    page = ui.SettingsPage()
    monkeypatch.setattr(ui.status, "read", lambda: {"controllers": [
        {"connection": "wired", "sleep": "unknown"}]})
    page.show_sleep_note()
    assert not page.sleep.isEnabled() and "cable" in page.sleep_now.text()
    monkeypatch.setattr(ui.status, "read", lambda: {"controllers": [
        {"connection": "wireless", "sleep": 10}]})
    page.show_sleep_note()
    assert page.sleep.isEnabled() and "10 minutes" in page.sleep_now.text()


def test_audio_settings_on_the_page():
    page = ui.SettingsPage()
    page.show_config(ui.tuning.Config(sidetone=-1))
    assert page.gather().sidetone == -1
    page.show_config(ui.tuning.Config(sidetone=40, switch_audio=True))
    c = page.gather()
    assert (c.sidetone, c.switch_audio) == (40, True)
    page.sidetone.setCurrentIndex(1)
    assert page.gather().sidetone == 0
    page.show_config(ui.tuning.Config(sidetone=55, sidetone_via="buff"))
    c = page.gather()
    assert (c.sidetone, c.sidetone_via, page.sidetone.currentIndex()) == (55, "buff", 3)
    page.show_config(ui.tuning.Config(sidetone=45, sidetone_via="raw", voice="deep"))
    assert page.gather().sidetone_via == "raw"
    assert "To hear the effect" in page.voice_route.text()
    page.sidetone.setCurrentIndex(3)
    assert "plays the changed voice" in page.voice_route.text()
    page.show_config(ui.tuning.Config(noise_filter=True, mic_sensitivity=0.75))
    assert page.gather().mic_sensitivity == 0.75
    page.noise_filter.setChecked(False)
    assert not page.mic_sensitivity.isEnabled()


def test_search_finds_settings_pages():
    page = ui.SettingsPage()
    def shown():
        return [page.nav.item(r).text().strip().lstrip("• ") for r in range(page.nav.count())
                if not page.nav.item(r).isHidden()]
    page.find_setting("dead zone")
    assert shown() == ["BUTTONS AND STICKS", "Sticks and triggers"]
    assert page.nav.currentItem().text().strip().lstrip("• ") == "Sticks and triggers"
    page.find_setting("noise")
    assert "Headset and mic" in shown() and "Rumble" not in shown()
    page.find_setting("")
    assert len(shown()) == page.nav.count()
    page.go("Lights")
    assert page.nav.currentItem().text().strip().lstrip("• ") == "Lights"


def test_descriptions_become_pop_ups_and_stay_searchable():
    label = ui.explain("Dead zone", "Ignores tiny movements near the middle.")
    assert "(?)" in label.text() and "tiny movements" in label.toolTip()
    w = ui.QWidget()
    long = ui.QLabel("First sentence here. " + "More detail that would take up room. " * 5, w)
    long.setWordWrap(True)
    short = ui.QLabel("Short and kept.", w)
    short.setWordWrap(True)
    ui.fold_descriptions(w)
    assert long.text().startswith("First sentence here.") and "(?)" in long.text()
    assert "More detail" in long.toolTip()
    assert short.text() == "Short and kept."
    page = ui.SettingsPage()
    page.find_setting("sidetone")  # only in the pop-up of "Hear your own voice"
    assert page.nav.currentItem().text().strip().lstrip("• ") == "Headset and mic"


def test_changed_pages_get_a_dot_and_reset():
    c = ui.tuning.Config(deadzone=0.1, buttons={"G2": "A"})
    assert ui.changed_fields(c, "Sticks and triggers") == ["dead zone"]
    assert ui.changed_fields(c, "Extra buttons") == ["extra buttons"]
    assert ui.changed_fields(c, "Rumble") == []
    page = ui.SettingsPage()
    page.show_config(c)
    page.check_dirty()
    texts = [page.nav.item(r).text() for r in range(page.nav.count())]
    assert "• Sticks and triggers" in texts and "   Rumble" in texts
    page.go("Sticks and triggers")
    page.reset_page()
    assert page.gather().deadzone == 0.0 and page.gather().buttons.get("G2") == "A"


def test_welcome_guide_saves_the_choices(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    monkeypatch.setattr(ui.tuning, "CONFIG_PATH", path)
    monkeypatch.setattr(ui, "WELCOMED", tmp_path / "welcomed")
    monkeypatch.setattr(ui, "driver_active", lambda: False)
    assert ui.needs_welcome()
    g = ui.WelcomeGuide()
    for row in range(g.starter.count()):
        if g.starter.item(row).data(ui.Qt.ItemDataRole.UserRole) == "shooter":
            g.starter.setCurrentRow(row)
    g.headset.setChecked(True)
    for _ in range(g.STEPS):
        g.move(1)
    c = ui.tuning.load(path)
    assert c.menu_button == ui.tuning.AUTO_MENU and c.switch_audio and c.hair  # shooter: hair triggers
    assert not ui.needs_welcome()


def test_headset_slider_boost():
    page = ui.AudioLive()
    page.loading = True
    page.volume.set(1.0)
    assert page.volume.value() == 1 and "boost" not in page.volume.label.text()
    page.volume.s.setValue(101)
    assert page.volume.value() == 1.01 and "boost" in page.volume.label.text()
    page.volume.s.setValue(150)
    assert page.volume.value() == 1.5


def test_type_single_units_and_step():
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    def enter(editor, text):
        editor.selectAll()
        QTest.keyClicks(editor, text)
        QTest.keyClick(editor, Qt.Key_Return)

    page = ui.SettingsPage()
    page.show_config(ui.tuning.Config(voice="custom", noise_filter=True))
    for slider, text, expected in ((page.rumble, "307", 3.07), (page.min_ms, "7", 7),
                                    (page.curve, "1.03", 1.03), (page.mouse_speed, "101", 1.01),
                                    (page.turbo_rate, "13", 13),
                                    (page.voice_pitch, "1.07", 1.07)):
        slider.setEnabled(True)
        enter(slider.label, text)
        assert slider.value() == expected
        slider.label.stepUp()
        assert slider.value() == round(expected + 1 / slider.ticks, 4)
        slider.s.setValue(slider.s.value() - 1)
        assert slider.value() == expected
    page.eq_values[0].setEnabled(True)
    enter(page.eq_values[0], "-3.7")
    assert page.eq_gains()[0] == -3.7
    slider = ui.QSlider()
    slider.setRange(30, 100)
    editor = ui.number_field(slider, suffix="%")
    enter(editor, "77")
    assert slider.value() == 77


def test_overlay_voice_selection_saves_immediately(monkeypatch, tmp_path):
    from buff import overlay, quickmenu
    from test_quickmenu import _menu
    menu = _menu(monkeypatch, ui.tuning.Config(), tmp_path)
    monkeypatch.setattr(quickmenu.micfilter, "voices_available", lambda: True)
    saved = []
    monkeypatch.setattr(quickmenu, "save_settings", lambda c, path: saved.append(c.voice))
    panel = overlay.Panel()
    panel.menu = menu
    monkeypatch.setattr(panel, "isVisible", lambda: True)
    menu.row = menu.ROWS.index("changer")
    panel.press("right")
    assert saved == ["deep"] and not panel.saver.isActive()
    panel.close()


def test_soundboard_assign_without_losing_tap():
    page = ui.SettingsPage()
    key = "PADDLE_L1"
    page.show_config(ui.tuning.Config(buttons={key: "A"}))
    page.adapt({"buttons": [key, "G1", "G5", "A"], "features": []})
    page.sound_key.setCurrentIndex(page.sound_key.findData(key))
    page.sound_pick.setCurrentIndex(page.sound_pick.findData("Buff - Victory.wav"))
    assert page.sound_assign.text() == "Replace"
    page.sound_action.setCurrentIndex(1)
    page.sound_assign.click()
    assert page.gather().hold[key] == "sound:Buff - Victory.wav"
    assert page.gather().buttons[key] == "A"
    page.sound_clear.click()
    assert key not in page.gather().hold
    page.sound_action.setCurrentIndex(0)
    page.sound_assign.click()
    assert page.gather().buttons[key] == "sound:Buff - Victory.wav"
    page.undo_changes()
    assert page.gather().buttons[key] == "A"
    page.adapt({"buttons": ["A", "VIEW", "HOME"], "features": []})  # (one without paddles)
    assert page.sound_key.findData(key) < 0
    assert page.sound_key.itemText(page.sound_key.findData("A")) == "A"


def test_controller_click_and_discard():
    from PySide6.QtTest import QTest
    view = ui.ControllerView()
    view.interactive = True
    clicks = []
    view.clicked.connect(clicks.append)
    view.resize(700, 450)
    view.show()
    app.processEvents()
    QTest.mouseClick(view, ui.Qt.MouseButton.LeftButton, pos=view.hit_boxes["A"].center().toPoint())
    assert clicks == ["A"]
    view.close()
    recorder = ui.Recorder()
    recorder.show()
    recorder.data.extend(b"fake")
    recorder.hide()
    assert not recorder.data and not recorder.save.isEnabled()


def test_explicit_record_and_save(monkeypatch, tmp_path):
    from buff import micfilter
    fake = tmp_path / "parec"
    fake.write_text("#!/bin/sh\nexec /usr/bin/head -c 480000 /dev/zero\n")
    fake.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(micfilter, "sounds_dir", lambda: tmp_path)
    recorder = ui.Recorder()
    recorder.show()
    recorder.record.click()
    recorder.proc.waitForFinished(3000)
    app.processEvents()
    assert recorder.save.isEnabled() and not list(tmp_path.glob("*.wav"))
    recorder.save.click()
    assert len(list(tmp_path.glob("*.wav"))) == 1 and not recorder.data
    recorder.close()


def test_linked_preset_and_independent_adjustments():
    page = ui.SettingsPage()
    page.show_config(ui.tuning.Config())
    page.aim_preset(ui.AIM_PRESETS[1][1])
    page.deadzone.set(.17)
    assert page.gather().right_same
    page.right_same.click()
    c = page.gather()
    assert not c.right_same and c.deadzone == c.r_deadzone == .17
    assert c.curve == c.r_curve == 1.6
    page.preset_side.setCurrentIndex(1)
    page.aim_preset(ui.AIM_PRESETS[2][1])
    c = page.gather()
    assert c.curve == .8 and c.r_curve == 1.6 and not c.right_same
