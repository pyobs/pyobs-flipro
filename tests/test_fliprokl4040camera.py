"""Unit tests for FliProKL4040Camera: mode, gain and black level control, with a fake driver."""

import asyncio
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock

import pytest

from pyobs_flipro import FliProCamera, FliProKL4040Camera

# the real tables list the device index out of gain order, e.g. 6.2 is index 59 and 11.0 is index 40
HIGH_TABLE = [(0.4, 1), (2.8, 25), (6.2, 59), (11.0, 40), (16.5, 62)]
LOW_TABLE = [(0.4, 1), (2.8, 25), (6.2, 59), (16.5, 62)]


def make_camera() -> FliProKL4040Camera:
    camera = FliProKL4040Camera(-20.0)
    camera.comm.set_state = AsyncMock()  # type: ignore[method-assign]
    camera.comm.send_event = AsyncMock()  # type: ignore[method-assign]
    camera._caps = SimpleNamespace(uiBlackLevelMax=16383)  # type: ignore[assignment]
    camera._gain_tables = [HIGH_TABLE, LOW_TABLE]
    camera._restore_defaults()
    return camera


def test_defaults() -> None:
    camera = make_camera()
    assert camera._gains == [16.5, 2.8]
    assert camera._black_levels == [15680, 15680]
    assert camera._mode_index() == 0


def test_nearest_gain_searches_by_value() -> None:
    from pyobs_flipro.kl4040 import nearest_gain as _nearest_gain

    assert _nearest_gain(HIGH_TABLE, 6.0) == (6.2, 59)
    assert _nearest_gain(HIGH_TABLE, 10.0) == (11.0, 40)
    with pytest.raises(ValueError):
        _nearest_gain(HIGH_TABLE, 20.0)


@pytest.mark.asyncio
async def test_gain_devices() -> None:
    camera = make_camera()
    await camera.set_gain(6.0)
    await camera.set_gain(5.0, device=1)
    assert camera._gains == [6.2, 6.2]
    states = [c.args[1] for c in camera.comm.set_state.await_args_list]  # type: ignore[attr-defined]
    last = [s for s in states if hasattr(s, "gain")][-1]
    assert last.gain == 6.2 and last.gains == [6.2, 6.2]
    with pytest.raises(ValueError):
        await camera.set_gain(2.8, device=2)
    with pytest.raises(ValueError):
        await camera.set_gain(30.0)


@pytest.mark.asyncio
async def test_offset_per_gain_device() -> None:
    camera = make_camera()
    await camera.set_offset(15800)
    assert camera._black_levels == [15800, 15680]
    await camera.set_offset(15605, device=1)
    assert camera._black_levels == [15800, 15605]
    state = [c.args[1] for c in camera.comm.set_state.await_args_list if hasattr(c.args[1], "offsets")][-1]  # type: ignore[attr-defined]
    assert state.offset == 15800.0 and state.offsets == [15800.0, 15605.0]
    for bad, device in [(15800, 2), (-1, 0), (20000, 0), (15800.5, 1), (20000, 1)]:
        with pytest.raises(ValueError):
            await camera.set_offset(bad, device=device)


def test_black_level_low_option_per_mode() -> None:
    camera = FliProKL4040Camera(setpoint=-10, black_level_low={2: 15605, 3: 15610})
    assert camera._mode_black_levels(0) == [15680, 15680]
    assert camera._mode_black_levels(1) == [15680, 15680]
    assert camera._mode_black_levels(2) == [15800, 15605]
    assert camera._mode_black_levels(3) == [15800, 15610]
    for bad in ({4: 15600}, {2: 15600.5}):
        with pytest.raises(ValueError, match="integer levels"):
            FliProKL4040Camera(setpoint=-10, black_level_low=bad)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_black_level_low_follows_the_mode() -> None:
    camera = FliProKL4040Camera(setpoint=-10, black_level_low={2: 15605})
    camera.comm.set_state = AsyncMock()  # type: ignore[method-assign]
    camera._caps = SimpleNamespace(uiBlackLevelMax=16383)  # type: ignore[assignment]
    camera._gain_tables = [HIGH_TABLE, LOW_TABLE]
    camera._restore_defaults()
    await camera.set_binning(2, 2)
    assert camera._black_levels == [15800, 15605]
    await camera.set_offset(15700, device=1)
    await camera.set_mode("Global reset")  # mode 3 has no low level of its own
    assert camera._black_levels == [15800, 15800]


def test_black_levels_are_checked_against_the_camera() -> None:
    camera = FliProKL4040Camera(setpoint=-10, black_level_low={2: 20000})
    camera._caps = SimpleNamespace(uiBlackLevelMax=16383)  # type: ignore[assignment]
    with pytest.raises(ValueError, match="outside"):
        camera._check_black_levels()


@pytest.mark.asyncio
async def test_mode_follows_shutter_and_binning() -> None:
    camera = make_camera()
    await camera.set_mode("Global reset", "Shutter")
    assert camera._mode_index() == 1
    await camera.set_binning(2, 2)
    assert camera._mode_index() == 3
    await camera.set_mode("Rolling reset")
    assert camera._mode_index() == 2
    with pytest.raises(Exception, match="Invalid"):
        await camera.set_mode("Global reset", "Other")
    with pytest.raises(Exception, match="Invalid"):
        await camera.set_mode("Nonsense", "Shutter")
    with pytest.raises(ValueError):
        await camera.set_binning(3, 3)
    assert camera.comm.send_event.await_count == 2  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_mode_change_resets_the_black_level_but_set_offset_holds() -> None:
    camera = make_camera()
    await camera.set_offset(15000)
    await camera.set_offset(15100, device=1)
    assert camera._black_levels == [15000, 15100]
    await camera.set_binning(2, 2)
    assert camera._black_levels == [15800, 15800]
    await camera.set_offset(15000)
    await camera.set_gain(2.8)
    assert camera._black_levels == [15000, 15800]


@pytest.mark.asyncio
async def test_reset_restores_defaults() -> None:
    camera = make_camera()
    await camera.set_mode("Global reset")
    await camera.set_gain(2.8)
    await camera.set_offset(15000)
    await camera.reset()
    assert (camera._shutter, camera._gains, camera._black_levels) == (0, [16.5, 2.8], [15680, 15680])


@pytest.mark.asyncio
async def test_other_camera_models_are_refused() -> None:

    camera = FliProKL4040Camera(-20.0)
    camera._caps = SimpleNamespace(uiDeviceType=0x01000400)  # type: ignore[assignment]
    camera._driver = object()  # type: ignore[assignment]
    with pytest.raises(ValueError, match="FliProCamera"):
        await camera._on_connected()


@pytest.mark.asyncio
async def test_on_connected_reads_modes_and_tables() -> None:

    camera = FliProKL4040Camera(-20.0)
    camera.comm.set_state = AsyncMock()  # type: ignore[method-assign]
    camera.comm.set_capabilities = AsyncMock()  # type: ignore[method-assign]
    camera.comm.register_event = AsyncMock()  # type: ignore[method-assign]
    camera._caps = SimpleNamespace(uiDeviceType=0x01004040, uiBlackLevelMax=16383)  # type: ignore[assignment]
    driver = SimpleNamespace(
        get_modes=lambda: [(i, f"mode {i}") for i in range(4)],
        get_gain_table=lambda table: HIGH_TABLE if table == 1 else LOW_TABLE,
    )
    camera._driver = driver  # type: ignore[assignment]
    await camera._on_connected()
    assert camera._gains == [16.5, 2.8]
    assert camera.comm.set_capabilities.await_args is not None  # type: ignore[attr-defined]
    published = {c.args[0].__name__: c.args[1] for c in camera.comm.set_capabilities.await_args_list}  # type: ignore[attr-defined]
    assert published["IMode"].modes == {"Shutter": ["Rolling reset", "Global reset"]}
    devices = published["IGain"].devices
    assert [d.label for d in devices] == ["high", "low"]
    assert devices[0].values == sorted(g for g, _ in HIGH_TABLE) and devices[1].values == sorted(
        g for g, _ in LOW_TABLE
    )

    driver.get_modes = lambda: [(0, "only one")]
    with pytest.raises(ValueError, match="4 modes"):
        await camera._on_connected()


def test_generic_camera_is_unchanged() -> None:
    from pyobs.interfaces import IGain, IMode

    camera = FliProCamera(-20.0)
    assert not isinstance(camera, (IGain, IMode))
    assert camera._binning_sizes() == [1, 2, 3, 4]
    assert FliProKL4040Camera(-20.0)._binning_sizes() == [1, 2]


@pytest.mark.asyncio
async def test_expose_sends_settings_in_order_and_only_when_changed() -> None:
    import numpy as np

    camera = make_camera()
    calls: list[tuple[str, tuple[object, ...]]] = []

    class Driver:
        device = type("D", (), {"friendly_name": "FLI", "serial_number": "1"})()

        def __getattr__(self, name: str) -> object:
            def call(*args: object) -> object:
                calls.append((name, args))
                return {"get_frame_size": 4, "read_exposure": np.zeros((2, 2), dtype=np.uint16)}.get(name, 0)

            return call

        def get_temperatures(self) -> tuple[float, float, float]:
            return 0.0, 0.0, 0.0

    camera._driver = Driver()  # type: ignore[assignment]
    camera._full_frame = (0, 0, 2, 2)
    camera._window = (0, 0, 2, 2)
    camera._wait_exposure = AsyncMock()  # type: ignore[method-assign]
    camera._change_exposure_status = AsyncMock()  # type: ignore[method-assign]
    await camera.set_mode("Global reset")
    await camera.set_gain(6.0)

    image = await camera._expose(0.1, False, asyncio.Event())
    names = [n for n, _ in calls]
    assert names[:5] == ["set_mode", "set_gain_index", "set_gain_index", "set_black_level", "set_black_level"]
    assert calls[0][1] == (1,)
    assert calls[1][1] == (1, 59) and calls[2][1] == (0, 25)  # table 1 is the high gain, table 0 the low gain
    assert calls[3][1] == (0, 15680) and calls[4][1] == (1, 15680)  # global reset default, channel 0 is the low gain
    assert image.header["FLI-MODE"] == 1 and image.header["GAIN"] == 6.2 and image.header["LOWGAIN"] == 2.8
    assert image.header["FLI-BLK"] == 15680 and image.header["FLI-BLKL"] == 15680

    calls.clear()
    await camera._expose(0.1, False, asyncio.Event())
    assert "set_mode" not in [n for n, _ in calls]


def make_window_camera(binning: int = 1) -> tuple[FliProKL4040Camera, list[tuple[str, tuple[object, ...]]]]:
    """Camera with a 40x30 sensor whose fake driver returns the frame of the area it was sent."""
    import numpy as np

    camera = make_camera()
    calls: list[tuple[str, tuple[object, ...]]] = []
    frame = np.arange(30 * 40, dtype=np.uint16).reshape(30, 40)

    class Driver:
        device = SimpleNamespace(friendly_name="Mock", serial_number="1")

        def __getattr__(self, name: str) -> object:
            def call(*args: object) -> object:
                calls.append((name, args))
                if name == "read_exposure":
                    return frame[::binning, ::binning]
                return {"get_frame_size": 4}.get(name, 0)

            return call

        def get_temperatures(self) -> tuple[float, float, float]:
            return 0.0, 0.0, 0.0

    camera._driver = Driver()  # type: ignore[assignment]
    camera._full_frame = (0, 0, 40, 30)
    camera._window = (0, 0, 40, 30)
    camera._binning = (binning, binning)
    camera._wait_exposure = AsyncMock()  # type: ignore[method-assign]
    camera._change_exposure_status = AsyncMock()  # type: ignore[method-assign]
    return camera, calls


@pytest.mark.asyncio
async def test_window_is_cut_from_a_full_frame() -> None:
    camera, calls = make_window_camera()
    await camera.set_window(4, 6, 10, 8)

    image = await camera._expose(0.1, False, asyncio.Event())

    assert ("set_image_area", (0, 0, 40, 30)) in calls  # the camera always gets the full sensor
    assert image.data.shape == (8, 10)
    assert image.data[0, 0] == 6 * 40 + 4 and image.data.flags["C_CONTIGUOUS"]
    assert (image.header["XORGSUBF"], image.header["YORGSUBF"]) == (4, 6)


@pytest.mark.asyncio
async def test_window_in_2x2_is_cut_in_binned_pixels() -> None:
    camera, calls = make_window_camera(binning=2)
    await camera.set_window(4, 6, 10, 8)

    image = await camera._expose(0.1, False, asyncio.Event())

    assert ("set_image_area", (0, 0, 40, 30)) in calls
    assert image.data.shape == (4, 5)  # 8x10 unbinned
    assert image.data[0, 0] == 3 * 2 * 40 + 2 * 2  # row 3, column 2 of the binned frame


@pytest.mark.asyncio
async def test_header_shows_the_window_that_the_image_has() -> None:
    camera, _ = make_window_camera(binning=2)
    await camera.set_window(5, 7, 11, 9)  # odd values, 2x2 can only start on even pixels

    image = await camera._expose(0.1, False, asyncio.Event())

    assert (image.header["XORGSUBF"], image.header["YORGSUBF"]) == (4, 6)
    assert image.data.shape == (4, 5)
    # the IWindow state keeps what was asked for
    set_state = cast(AsyncMock, camera.comm.set_state)
    _, state = set_state.await_args_list[-1].args
    assert (state.x, state.y, state.width, state.height) == (5, 7, 11, 9)


@pytest.mark.asyncio
async def test_set_window_refuses_a_window_outside_the_sensor() -> None:
    camera, _ = make_window_camera()
    with pytest.raises(ValueError, match="not inside"):
        await camera.set_window(35, 0, 10, 10)
    assert camera._window == (0, 0, 40, 30)  # unchanged
