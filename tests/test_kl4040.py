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


def test_apply_settings_with_a_separate_low_black_level() -> None:
    driver = FakeDriver()
    kl4040.apply_settings(driver, 2, [59, 25], 15800, 15605)  # type: ignore[arg-type]
    assert driver.calls[-2:] == [("set_black_level", (0, 15605)), ("set_black_level", (1, 15800))]


def test_default_black_levels() -> None:
    assert kl4040.DEFAULT_BLACK_LEVELS == {0: 15680, 1: 15680, 2: 15800, 3: 15800}


def test_header_cards() -> None:
    cards = kl4040.header_cards(2, [16.5, 2.8], 15800)
    assert cards["FLI-MODE"][0] == 2 and cards["LOWGAIN"][0] == 2.8 and cards["FLI-BLK"][0] == 15800
    assert cards["FLI-BLKL"][0] == 15800
    assert kl4040.header_cards(2, [16.5, 2.8], 15800, 15605)["FLI-BLKL"][0] == 15605
    assert all(len(key) <= 8 for key in cards)  # longer keys would become HIERARCH cards


@pytest.mark.parametrize(
    "mode, expected",
    [(0, (1.0, 3.75, 72000)), (1, (1.0, 3.75, 72000)), (2, (2.45, 9.5, 146000)), (3, (2.45, 9.5, 146000))],
)
def test_detector_cards_default_gains(mode: int, expected: tuple[float, float, int]) -> None:
    cards = kl4040.header_cards(mode, [16.5, 2.8], 15800)
    assert (cards["DET-GAIN"][0], cards["DET-RON"][0], cards["DET-SATU"][0]) == expected


@pytest.mark.parametrize("gains", [[6.2, 2.8], [16.5, 6.2]])
def test_detector_cards_other_gains(gains: list[float]) -> None:
    cards = kl4040.header_cards(0, gains, 15680)
    assert not {"DET-GAIN", "DET-RON", "DET-SATU"} & cards.keys()


SENSOR = (4096, 4096)


def test_window_crop_full_frame_is_the_whole_frame() -> None:
    window, crop = kl4040.window_crop((0, 0, 4096, 4096), (1, 1), SENSOR)
    assert window == (0, 0, 4096, 4096) and crop == (slice(0, 4096), slice(0, 4096))
    window, crop = kl4040.window_crop((0, 0, 4096, 4096), (2, 2), SENSOR)
    assert window == (0, 0, 4096, 4096) and crop == (slice(0, 2048), slice(0, 2048))


def test_window_crop_box_in_1x1() -> None:
    window, crop = kl4040.window_crop((100, 200, 1000, 800), (1, 1), SENSOR)
    assert window == (100, 200, 1000, 800) and crop == (slice(200, 1000), slice(100, 1100))


def test_window_crop_box_in_2x2_is_in_binned_pixels() -> None:
    window, crop = kl4040.window_crop((100, 200, 1000, 800), (2, 2), SENSOR)
    assert window == (100, 200, 1000, 800) and crop == (slice(100, 500), slice(50, 550))


def test_window_crop_odd_offsets_in_2x2_are_rounded_down() -> None:
    window, crop = kl4040.window_crop((1, 3, 1001, 801), (2, 2), SENSOR)
    assert window == (0, 2, 1000, 800)  # what the frame shows
    assert crop == (slice(1, 401), slice(0, 500))


def test_window_crop_window_smaller_than_a_binned_pixel_keeps_one_pixel() -> None:
    window, crop = kl4040.window_crop((4095, 4095, 1, 1), (2, 2), SENSOR)
    assert crop == (slice(2047, 2048), slice(2047, 2048)) and window == (4094, 4094, 2, 2)


@pytest.mark.parametrize(
    "window", [(0, 0, 0, 10), (0, 0, 10, 0), (-1, 0, 10, 10), (0, -1, 10, 10), (4000, 0, 200, 10), (0, 4090, 10, 10)]
)
def test_window_crop_refuses_a_window_outside_the_sensor(window: tuple[int, int, int, int]) -> None:
    with pytest.raises(ValueError, match="not inside"):
        kl4040.window_crop(window, (1, 1), SENSOR)


def test_apply_settings_sends_only_what_changed() -> None:
    driver = FakeDriver()
    sent = (3, [59, 25], [15800, 15605])
    kl4040.apply_settings(driver, 3, [59, 25], 15800, 15605, sent)  # type: ignore[arg-type]
    assert driver.calls == []
    kl4040.apply_settings(driver, 3, [60, 25], 15800, 15605, sent)  # type: ignore[arg-type]
    assert driver.calls == [("set_gain_index", (1, 60))]
    driver.calls.clear()
    kl4040.apply_settings(driver, 3, [59, 25], 15800, 15700, sent)  # type: ignore[arg-type]
    assert driver.calls == [("set_black_level", (0, 15700))]


def test_apply_settings_sends_everything_with_a_new_mode() -> None:
    driver = FakeDriver()
    kl4040.apply_settings(driver, 2, [59, 25], 15800, 15605, (3, [59, 25], [15800, 15605]))  # type: ignore[arg-type]
    assert [name for name, _ in driver.calls] == ["set_mode", "set_gain_index", "set_gain_index"] + [
        "set_black_level"
    ] * 2
