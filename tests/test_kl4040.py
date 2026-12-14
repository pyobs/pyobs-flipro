"""Tests for the KL4040 settings shared by the module and the GUI."""

from __future__ import annotations

import pytest

from pyobs_flipro import kl4040

# the real tables list the device index out of gain order, e.g. 6.2 is index 59 and 11.0 is index 40
HIGH_TABLE = [(0.4, 1), (2.8, 25), (6.2, 59), (11.0, 40), (16.5, 62)]
LOW_TABLE = [(0.4, 1), (2.8, 25), (6.2, 59), (16.5, 62)]


class FakeDriver:
    def __init__(self, modes: int = 4, tables: tuple[list[tuple[float, int]], list[tuple[float, int]]] | None = None):
        self.calls: list[tuple[str, tuple[object, ...]]] = []
        self.modes = modes
        self.tables = {0: LOW_TABLE, 1: HIGH_TABLE} if tables is None else {0: tables[0], 1: tables[1]}

    def get_modes(self) -> list[tuple[int, str]]:
        return [(i, f"mode {i}") for i in range(self.modes)]

    def get_gain_table(self, table: int) -> list[tuple[float, int]]:
        return self.tables[table]

    def __getattr__(self, name: str) -> object:
        def call(*args: object) -> None:
            self.calls.append((name, args))

        return call


def test_is_kl4040() -> None:
    assert kl4040.is_kl4040(0x01004040)
    assert not kl4040.is_kl4040(0x01000400)


def test_nearest_gain_searches_by_value() -> None:
    assert kl4040.nearest_gain(HIGH_TABLE, 6.0) == (6.2, 59)
    assert kl4040.nearest_gain(HIGH_TABLE, 10.0) == (11.0, 40)
    with pytest.raises(ValueError):
        kl4040.nearest_gain(HIGH_TABLE, 20.0)


def test_mode_index() -> None:
    assert [kl4040.mode_index(s, b) for b in (1, 2) for s in (0, 1)] == [0, 1, 2, 3]


def test_read_modes_and_tables() -> None:
    modes, tables = kl4040.read_modes_and_tables(FakeDriver())  # type: ignore[arg-type]
    assert len(modes) == 4 and tables == [HIGH_TABLE, LOW_TABLE]  # in the order of GAIN_DEVICES
    with pytest.raises(ValueError, match="4 modes"):
        kl4040.read_modes_and_tables(FakeDriver(modes=1))  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        kl4040.read_modes_and_tables(FakeDriver(tables=([], LOW_TABLE)))  # type: ignore[arg-type]


def test_apply_settings_sends_mode_first_and_black_level_last() -> None:
    driver = FakeDriver()
    kl4040.apply_settings(driver, 3, [59, 25], 15800)  # type: ignore[arg-type]
    assert driver.calls == [
        ("set_mode", (3,)),
        ("set_gain_index", (1, 59)),  # table 1 is the high gain
        ("set_gain_index", (0, 25)),  # table 0 is the low gain
        ("set_black_level", (0, 15800)),
        ("set_black_level", (1, 15800)),
    ]


def test_header_cards() -> None:
    cards = kl4040.header_cards(2, [16.5, 2.8], 15800)
    assert cards["FLI-MODE"][0] == 2 and cards["LOWGAIN"][0] == 2.8 and cards["FLI-BLK"][0] == 15800
    assert all(len(key) <= 8 for key in cards)  # longer keys would become HIERARCH cards
