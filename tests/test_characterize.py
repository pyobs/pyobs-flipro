"""Run every step of tools/characterize.py against the simulated camera."""

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

TOOLS = Path(__file__).parent.parent / "tools"


@pytest.fixture(scope="module")
def char() -> ModuleType:
    sys.path.insert(0, str(TOOLS))
    spec = importlib.util.spec_from_file_location("characterize", TOOLS / "characterize.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def run(char: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    monkeypatch.setattr(char.time, "sleep", lambda s: None)
    monkeypatch.setattr(char, "STABLE_TIME_S", 0.0)
    monkeypatch.setattr(char, "POLL_S", 0.0)
    monkeypatch.setattr(char, "RAMP_STEP_S", 0.0)

    def _run(*args: str) -> None:
        monkeypatch.setattr(sys, "argv", ["characterize.py", *args, "--mock", "--out", str(tmp_path)])
        char.main()

    return _run


def unit_folder(tmp_path: Path) -> Path:
    (folder,) = [p.parent for p in tmp_path.glob("*/*/meta.json")]
    return folder


def read(folder: Path, name: str) -> list[dict]:  # type: ignore[type-arg]
    return [json.loads(line) for line in (folder / f"{name}.jsonl").read_text().splitlines()]


def test_info(run, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    run("info")
    meta = json.loads((unit_folder(tmp_path) / "meta.json").read_text())
    assert meta["serial"] == "MOCK0001"
    assert meta["modes"]["1"]["hdr"] is True
    assert len(meta["gain_tables"]["high"]) == 4


def test_bias_reference_options(run, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    run("bias", "--modes", "1", "--mode", "1", "--black-level", "500", "--gain-positions", "0", "--black-levels", "700")
    records = read(unit_folder(tmp_path), "bias")
    assert {r["setting"]["mode"] for r in records} == {1}
    assert {r["setting"]["black"] for r in records} == {500, 700}


def test_bias(run, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    run("bias", "--gain-positions", "0", "3", "--black-levels", "0", "100")
    records = read(unit_folder(tmp_path), "bias")
    labels = {r["label"] for r in records}
    # high table in both modes, low table in the HDR mode, and two more black levels
    assert len(labels) == 2 * 2 + 1 + 2
    hdr = [r for r in records if r["setting"]["hdr"]]
    assert {"merged", "low", "high"} <= set(hdr[0]["channels"])
    assert set(records[0]["channels"]) == {"merged"}
    noise = records[0]["channels"]["merged"]["noise_std_adu"]
    assert noise == pytest.approx(3.0, rel=0.2)  # read noise 3 e- at 1 e-/ADU


def test_readout(run, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    run("readout", "--binnings", "1", "2", "4")
    records = read(unit_folder(tmp_path), "readout")
    assert {(r["setting"]["mode"], r["bins"]) for r in records} == {(m, b) for m in (0, 1) for b in (1, 2)}
    assert all(r["frame_s"] >= 0 for r in records)


def test_flat_and_report(run, char: ModuleType, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    run("bias", "--gain-positions", "0", "1")
    run("flat", "--modes", "1", "--gain-positions", "0")
    folder = unit_folder(tmp_path)
    flat = read(folder, "flat")
    assert flat and {"merged", "low", "high"} == set(flat[0]["channels"])
    out = char.Output(folder)
    rows = {(r["label"], r["channel"]): r for r in char.gain_table(out)}
    merged = next(r for (label, c), r in rows.items() if c == "merged_high")
    assert merged["e_per_adu"] == pytest.approx(1.0, rel=0.05)  # gain 1 in the mock
    assert merged["read_noise_e"] == pytest.approx(3.0, rel=0.2)
    pytest.importorskip("matplotlib")
    run("report")
    assert (folder / "images" / "flat.png").exists()
    assert (folder / "gain_fit.csv").exists()
    assert (folder / "flat.csv").exists()


def test_short(run, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    run("short")
    records = read(unit_folder(tmp_path), "short")
    assert len(records) >= 8
    level = [r["channels"]["merged"]["level"] for r in records]
    assert level[-1] > level[0]


def test_temperature(run, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    run("temperature", "--temperatures", "10", "0", "--dark-exposures", "100")
    records = read(unit_folder(tmp_path), "temperature")
    assert [r["target"] for r in records] == [10, 0]
    dark = [r["channels"]["merged"]["dark_adu_per_s_mean"] for r in records]
    assert dark[0] > dark[1] > 0  # colder is darker


def test_temperature_measures_all_modes_at_each_temperature(run, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    run("temperature", "--modes", "0", "1", "--temperatures", "10", "0", "--dark-exposures", "100")
    records = read(unit_folder(tmp_path), "temperature")
    assert [(r["target"], r["setting"]["mode"]) for r in records] == [(10, 0), (10, 1), (0, 0), (0, 1)]


def test_pixels(run, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    run("pixels", "--no-cooling", "--frames", "6")
    (record,) = read(unit_folder(tmp_path), "pixels")
    assert record["frames"] == 6
    assert record["std_median"] == pytest.approx(3.0, rel=0.3)


def test_flat_resumes_after_an_interruption(  # type: ignore[no-untyped-def]
    run, char: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = char.Camera.grab
    calls = {"n": 0}

    def failing_grab(self, exposure_s):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] == 30:
            raise RuntimeError("camera lost")
        return original(self, exposure_s)

    monkeypatch.setattr(char.Camera, "grab", failing_grab)
    with pytest.raises(RuntimeError):
        run("flat", "--modes", "1", "--gain-positions", "0")
    monkeypatch.setattr(char.Camera, "grab", original)

    folder = unit_folder(tmp_path)
    (plan,) = read(folder, "flat_plan")
    first = read(folder, "flat_raw")
    assert 0 < len(first) < len(plan["ladder"])
    assert not (folder / "flat.jsonl").exists()

    run("flat", "--modes", "1", "--gain-positions", "0", "--resume")
    assert len(read(folder, "flat_plan")) == 1  # the same ladder was used
    raw = read(folder, "flat_raw")
    assert [r["exposure"] for r in raw] == plan["ladder"]
    assert raw[: len(first)] == first
    flat = read(folder, "flat")
    assert [r["exposure"] for r in flat] == plan["ladder"]
    assert all(r["plan_time"] == plan["time"] for r in flat)

    run("flat", "--modes", "1", "--gain-positions", "0", "--resume")  # complete: nothing is measured again
    assert len(read(folder, "flat_raw")) == len(plan["ladder"]) and len(read(folder, "flat")) == len(plan["ladder"])

    run("flat", "--modes", "1", "--gain-positions", "0")  # without --resume the setting is measured again
    assert len(read(folder, "flat_plan")) == 2


def test_flat_does_not_resume_with_other_light(  # type: ignore[no-untyped-def]
    run, char: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = char.Camera.grab
    calls = {"n": 0}

    def failing_grab(self, exposure_s):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] == 30:
            raise RuntimeError("camera lost")
        return original(self, exposure_s)

    monkeypatch.setattr(char.Camera, "grab", failing_grab)
    with pytest.raises(RuntimeError):
        run("flat", "--modes", "1", "--gain-positions", "0")
    monkeypatch.setattr(char.Camera, "grab", original)
    mock_driver = sys.modules["mock_driver"]
    monkeypatch.setattr(mock_driver, "LIGHT_E_PER_S", 2 * mock_driver.LIGHT_E_PER_S)
    with pytest.raises(SystemExit, match="light changed"):
        run("flat", "--modes", "1", "--gain-positions", "0", "--resume")
    assert not (unit_folder(tmp_path) / "flat.jsonl").exists()


def test_pixels_measures_all_modes_in_one_pass(run, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    run("pixels", "--no-cooling", "--frames", "6", "--modes", "0", "1")
    records = read(unit_folder(tmp_path), "pixels")
    assert [r["setting"]["mode"] for r in records] == [0, 1]


def test_blackchan_varies_one_channel_at_a_time(run, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    run("blackchan", "--modes", "0", "--black-level", "100", "--black-levels", "50", "150")
    records = read(unit_folder(tmp_path), "blackchan")
    assert [(r["channel"], r["level"]) for r in records] == [("ldr", 50), ("ldr", 150), ("hdr", 50), ("hdr", 150)]
    ldr, hdr = records[0]["setting"], records[2]["setting"]
    assert (ldr["black"], ldr["black_hdr"]) == (50, None)
    assert (hdr["black"], hdr["black_hdr"]) == (100, 50)


def test_merged_fit_leaves_out_the_switch(char: ModuleType) -> None:
    # (signal, share of saturated pixels in the high image, variance); the high image signal is the merged signal here
    points = [(100, 0.0, 120), (500, 0.0, 600), (1500, 0.0, 1800), (2500, 0.0, 3000)]  # high part
    points += [(3300, 0.0, 160000), (3700, 0.2, 90000)]  # the switch, variance jumps
    points += [(5000, 1.0, 5600), (9000, 1.0, 10000), (15000, 1.0, 17000)]  # low part
    flat = [
        {
            "label": "x",
            "channels": {
                "merged": {"sat_frac": 0, "signal_adu": s, "variance_adu2": v},
                "high": {"sat_frac": sat, "signal_adu": s, "variance_adu2": 1.0},
            },
        }
        for (s, sat, v) in points
    ]
    fs = {"x": {"high": 4095.0, "merged": 65535.0}}
    assert [r["variance_adu2"] for r in char.merged_points(flat, fs, "x", "merged_high")] == [120, 600, 1800, 3000]
    assert [r["variance_adu2"] for r in char.merged_points(flat, fs, "x", "merged_low")] == [5600, 10000, 17000]


def test_mock_sensor_reading_is_not_in_degc(char: ModuleType) -> None:
    from mock_driver import MockDriver, mock_devices  # type: ignore

    mock = MockDriver(mock_devices()[0])
    mock.set_temperature_set_point(-10.0)
    assert mock.get_temperatures()[2] == -10.0
    assert mock.get_sensor_temperature() == pytest.approx(-242, abs=3)  # a raw count, as on the KL4040


def test_flat_has_a_ladder_for_the_high_image(run, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    run("flat", "--modes", "1", "--gain-positions", "0")
    (plan,) = read(unit_folder(tmp_path), "flat_plan")
    assert len(plan["ladder"]) > 12  # the merged ladder (12) plus the one of the high image
    assert plan["ladder"] == sorted(set(plan["ladder"]))


def test_mock_breaks_after_a_narrow_window_like_the_real_camera() -> None:
    from mock_driver import MockDriver  # type: ignore

    driver = MockDriver()
    driver.open()
    driver.set_image_area(0, 10, driver.width, 20)  # full width strips are fine
    for _ in range(2):
        driver.start_exposure()
        assert driver.read_exposure_unpacked(0)["merged"].shape == (20, driver.width)

    driver.set_image_area(0, 0, 64, 64)
    driver.start_exposure()
    assert driver.read_exposure_unpacked(0)["merged"].shape == (64, 64)  # the first read works
    driver.set_image_area(0, 0, driver.width, driver.height)
    driver.start_exposure()
    with pytest.raises(ValueError, match="Could not fetch frame"):
        driver.read_exposure_unpacked(0)

    driver.close()
    driver.open()  # reopening cures it
    driver.start_exposure()
    assert driver.read_exposure_unpacked(0)["merged"].shape == (driver.height, driver.width)
