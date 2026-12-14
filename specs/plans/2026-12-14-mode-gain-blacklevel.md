# Plan: Mode, gain and black level control in `FliProCamera`

Status: proposal (not approved)

Tracks: none yet

## Recommendation

Implement `IGain` and `IMode` in `FliProCamera`, following `pyobs-asi`, but with one change to Tim's idea: do not
expose the four SDK modes as one group. Expose a group `Shutter` (`Rolling reset`, `Global reset`) and let `IBinning`
(1x1, 2x2) pick between the 1x1 and 2x2 mode. That keeps binning and mode from contradicting each other. This depends on
one camera test (see "Binning"); if it fails, fall back to Tim's group `Mode` with the four SDK mode names and binning
fixed by the mode. `set_gain` sets the high gain (nearest table value), `set_offset` the black level, the low gain is a
YAML parameter only. Everything is applied on the SDK thread right before the exposure, as binning is today.

Labels: **known** = measured by Tim or read in code/header, **inferred** = my conclusion, **unknown** = needs the camera.

## Problem

The module sets none of mode, gain or black level, so it runs in whatever state the camera is in (left by a power
cycle, `tools/characterize.py` or the GUI). Its FITS header says nothing about them. The driver has all calls since
36bc928 (`get_mode_count`, `get_modes`, `set_mode`, `get_gain_table(t)`, `get_gain_index(t)`, `set_gain_index(t, i)`,
`get_black_level(ch)`, `set_black_level(ch, v)`; table 0 low / 1 high, channel 0 LDR / 1 HDR).

## Design

### 1. Interface mapping

| Call | Driver calls (one `_run_blocking_or_raise` closure in `_expose._start`) |
|---|---|
| `IMode.set_mode(name, "Shutter")` | stored, then `set_mode(index)` with index = shutter + 2 * (binning == 2) |
| `IBinning.set_binning(x, y)` | stored, selects the 1x1 or 2x2 mode as above (see Binning) |
| `IGain.set_gain(g)` | `set_gain_index(1, device index of the high table entry nearest to g)` |
| `IGain.set_offset(b)` | `set_black_level(0, b)` and `set_black_level(1, b)` (both, as `characterize.py` does) |
| YAML `low_gain` (default 2.8) | `set_gain_index(0, nearest low table entry)` |

- Order per exposure: `set_mode`, gain indices, black levels, image area, exposure time. The header says to set the
  mode first and the gains after (**known**, `FPROSensor_SetGainIndex` doc), whether `SetMode` also resets the black
  level is **unknown**, so it is set after the mode.
- Gain tables are read once at open. Device indices are not monotonic in gain (6.2 is index 59, 11.0 is index 40,
  **known** from `meta.json`), so the lookup must search by value, never compute indices.
- `set_gain` outside the table range (0.4 to 16.5) raises `ValueError`; inside it rounds, and the state publishes the
  value actually used. `set_offset` must be an integer in 0 to `caps.uiBlackLevelMax` (16383), else `ValueError`.
- Low gain 0.4 is rejected as YAML value (unphysical fits, **known**). Above 6 the low image clips at 15680
  (**known**), the module logs a warning, it does not refuse.
- `set_mode` raises `InvalidArgumentError` for unknown group or name and sends `ModeChangedEvent`, as `pyobs-asi`.

### 2. Defaults and persistence

- At `open()`: read mode count, mode names (check they match the expected four, else log an error and expose them
  1:1), both gain tables, and the current mode/gains/black level (logged only). Then set the configured defaults:
  shutter `Rolling reset`, binning 1x1, low 2.8, high 16.5, black level by mode. `reset()` restores them (like ASI).
- Black level default per mode: 15680 in mode 0, 15800 in modes 1 to 3 (**known**, high image clips at zero in 2x2
  at 16.5). YAML `black_level: {0: 15680, 1: 15800, 2: 15800, 3: 15800}`. Changing shutter or binning resets the black
  level to the default of the new mode and logs it; an explicit `set_offset` holds until the next mode change.
- Persistence across power cycles: the setpoint is **known** to reset (comes up at -10 degC). For mode, gain and
  black level it is **unknown**, and whether the observed defaults (mode 0, 25, 62, 15680) are firmware defaults is
  **unknown**. The design does not depend on it: the module sets all values at open and before each exposure.
- Cost of `set_mode` per exposure is **unknown**. If it is slow, apply mode/gains/black level only when changed, plus
  once after open (keep a "dirty" flag). Start with "only when changed" and verify with a read back in a camera test.

### 3. Binning, window and black level per mode

What the code and data show:
- `FPROSensor_SetBinning` is a separate SDK call from `FPROSensor_SetMode` (**known**, header). The header does not
  say how they interact.
- `uiBinningsTableSize` is 4 bytes, i.e. one 32-bit table entry (**known**, `meta.json`, header layout). Its value was
  never read (the driver has no `FPROSensor_GetBinningTable` wrapper). So 3x3 and 4x4, which the module advertises
  today, are probably invalid (**inferred**).
- Mode 0 with `set_binning(2, 2)` delivered 2048x2048 frames (`readout.jsonl`, **known**), with low/high bias
  102.8/53.3 ADU, close to mode 2's low bias of 104.8 (**known**). So SDK binning 2x2 may be the same hardware path as
  mode 2 (**inferred**, weak).
- In modes 2 and 3, after `set_binning(1, 1)`, `characterize.py` got frames whose size matched
  `get_image_area() // get_binning()` (else `_clean` would have raised, **known** from code). So after `SetMode(2)`
  either `get_binning()` reports 2x2 or the image area halves. Which one is **unknown**.
- The module calls `set_binning(*self._binning)` and `set_image_area` with unbinned sizes before every exposure.
  Whether `set_binning(1, 1)` in mode 2 switches back to 1x1, fails, or is ignored is **unknown**. The FITS header and
  `set_biassec_trimsec` would report 1x1 for a 2x2 frame in today's code (**known** bug risk).

Camera test needed (one short script, camera free): for each mode, `get_binning()`, `get_image_area()`,
`get_frame_size()`; then `set_binning(2,2)` in mode 0 and `set_binning(1,1)` in mode 2 and read back mode, binning,
area and frame shape; read the binning table; window with offset in mode 2 (binned or unbinned coordinates).
Result decides between the recommended mapping (binning selects mode) and the fallback (mode selects binning, IBinning
capabilities then only list the mode's binning and `set_binning` with another value raises).

### 4. Capabilities and state

- `ModeCapabilities(modes={"Shutter": ["Rolling reset", "Global reset"]})`, `ModeState({"Shutter": ...})`.
- `BinningCapabilities`: 1x1 and 2x2 only (from the binning table if a driver wrapper is added).
- `GainState(gain=<high gain used>, offset=<black level used>)`, published at open, on change and after reset.
- FITS header: `GAIN` = high gain, offset via `FrameSettings.offset`, plus own keys for SDK mode name, low gain and
  both black levels. No `DET-GAIN`: e-/ADU of the merged image is not understood (**known**), so none is written.

### 5. Tests

Unit tests (`tests/test_fliprocamera.py`, `MagicMock` driver or `tools/mock_driver.py` extended to four modes and the
real tables): nearest gain lookup with non-monotonic indices; range errors for gain and offset; group/mode errors;
mode change resets offset to the mode default, explicit offset survives until the next mode change; call order in
`_start` (mode before gains before black level); `open()` applies defaults and publishes capabilities and state;
`reset()` restores; header keys; all driver calls happen inside `_run_blocking_or_raise` (driver mock asserts the
thread name `flipro-sdk`).

Real camera: the binning test above; read back mode/gains/black level after `open()` and after an exposure; bias
level per mode at default black level (high image not clipped); power cycle and read the values before the module
sets them; timing of `set_mode` per exposure; a full `FliProCamera` run in each mode.

## Risks and open questions

- Mode/binning interaction is the main unknown; it can produce wrong FITS binning or "Invalid image size".
- Whether the HDR black level channel is accepted on the KL4040 is **unknown** (`characterize.py` swallows the error).
  The module should log, not ignore, a failure.
- The module reads only the merged image, whose level jump at the plane switch is not understood. Gain controls do not
  fix that; photometry with it stays unvalidated. A later option is reading the high image only.
- `IGain` has one gain, the camera two. Clients that set "gain" may not know it is the high plane only.
- `read_exposure` still fails on windows narrower than the sensor (existing TODO), more likely to show up with 2x2.
- Black level defaults were measured at -10 degC; the bias shifts a few ADU with temperature (**known**, two points).

## Alternatives considered

- **Tim's group `Mode` with four modes**: simplest, maps 1:1 to the SDK. But mode and `IBinning` can disagree and
  the user must know binning is in the mode. Kept as fallback.
- **`IGain` only, mode and low gain in YAML**: least code, but switching to global reset or 2x2 for speed needs a
  restart. Acceptable if nobody switches at night (ask Tim).
- **All in YAML, no runtime interface**: safest for data consistency, no header ambiguity. Loses runtime control; worth
  it only if the settings never change per observation.
- **Low gain as an `IMode` group with presets**: postponed until the merged image is understood; one YAML value is
  enough now.
- **Presets like `pyobs-asi` (`Gain` group: "Faint", "Bright")**: not useful with one recommended setting per plane.

## Implementation checklist

- [ ] Camera test for mode/binning/window (needs the camera free).
- [ ] Decide mapping (shutter + binning, or four modes) from the result.
- [ ] Optional: driver wrapper for `FPROSensor_GetBinningTable`.
- [ ] `FliProCamera`: `IGain`, `IMode`, YAML parameters, apply in `_start`, header keys, `reset()`.
- [ ] Unit tests, ruff, black, pyrefly, `pytest tests`.
- [ ] Run on the camera in each mode.
