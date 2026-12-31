"""Quiet hours can be turned off by making start and end equal."""

from types import SimpleNamespace

import sellbird.main as main_mod
from sellbird.main import in_quiet_hours


def _config(start, end):
    return SimpleNamespace(usage=SimpleNamespace(
        quiet_hours=SimpleNamespace(start=start, end=end, timezone="Asia/Karachi")))


def test_equal_start_and_end_disables_quiet_hours():
    assert in_quiet_hours(_config("00:00", "00:00")) is False


def test_wrapping_window_is_quiet_inside_and_open_outside(monkeypatch):
    class Night(main_mod.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 29, 23, 30)

    monkeypatch.setattr(main_mod, "datetime", Night)
    assert in_quiet_hours(_config("22:00", "07:00")) is True

    class Day(main_mod.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 29, 12, 0)

    monkeypatch.setattr(main_mod, "datetime", Day)
    assert in_quiet_hours(_config("22:00", "07:00")) is False
