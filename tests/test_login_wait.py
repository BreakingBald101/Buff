"""Started at boot, before anyone has logged in: wait, don't fail over and over."""

import subprocess
from types import SimpleNamespace

import pytest

from buff import driver


@pytest.fixture
def world(monkeypatch):
    w = SimpleNamespace(access=False, screen=False, sent=[], slept=[])
    monkeypatch.setattr(driver, "may_create", lambda: w.access)
    monkeypatch.setattr(driver, "at_the_screen", lambda: w.screen)
    monkeypatch.setattr(driver.os.path, "exists", lambda p: True)
    monkeypatch.setattr(driver.sdnotify, "notify", lambda m, fds=None: w.sent.append(m))
    return w


def test_waits_for_login_then_for_access(world):
    def sleep(s):
        world.slept.append(s)
        world.screen = len(world.slept) >= 3
        world.access = len(world.slept) >= 5  # a moment after the login
    driver.wait_for_login([], sleep)
    assert world.access and world.slept == [2, 2, 2, 0.25, 0.25]
    assert world.sent[0].startswith("READY=1")


def test_no_wait_with_access(world):
    world.access = True
    driver.wait_for_login([], lambda s: pytest.fail("waited"))
    assert not world.sent


def test_missing_rule_is_still_reported_soon(world):
    world.screen = True
    driver.wait_for_login([], world.slept.append)
    assert sum(world.slept) <= 5 and not world.sent


def test_stops_while_waiting(world):
    stopping = []
    driver.wait_for_login(stopping, lambda s: stopping.append(True))


@pytest.mark.parametrize("state,code,expected", [
    ("lingering", 0, False), ("online", 0, False), ("active", 0, True), ("", 1, True)])
def test_at_the_screen(monkeypatch, state, code, expected):
    monkeypatch.setattr(driver.subprocess, "run", lambda *a, **k:
                        subprocess.CompletedProcess(a, code, state + "\n", ""))
    assert driver.at_the_screen() is expected
