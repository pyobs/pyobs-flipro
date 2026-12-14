# Plan: Mode, gain and black level control in `FliProCamera`

Status: proposal (not approved)

Repos: pyobs-flipro, pyobs-core (IGain), pyobs-asi, pyobs-qhyccd, pyobs-iagvt, pyobs-gui (check only)

Tracks: none yet

## Recommendation

Implement `IGain` and `IMode` in `FliProCamera`, following `pyobs-asi`, with two changes. First, expose an `IMode`
group `Shutter` (`Rolling reset`, `Global reset`) and let `IBinning` (1x1, 2x2) pick the 1x1 or 2x2 mode, so mode and
binning cannot contradict each other. This depends on one camera test (see 4); if it fails, fall back to Tim's group
`Mode` with the four SDK modes. Second, give `IGain` in pyobs-core a device index (`device: int = 0`) and a
`GainCapabilities`, so both Kepler gains are set at runtime (0 = high, 1 = low); `set_offset` sets the black level
(device 0 only). All is applied on the SDK thread before the exposure. The core change touches every `IGain`
implementer, so pyobs-core goes first (see 5).

Labels: **known** = measured by Tim or read in code/header, **inferred** = my conclusion, **unknown** = needs the camera
or a check not done yet.

## Problem

The module sets none of mode, gain or black level, so it runs in whatever state the camera is in, and the FITS header
says nothing about them. The driver has all calls since 36bc928 (`set_mode`, `get_gain_table(t)`, `set_gain_index(t,
i)`, `set_black_level(ch, v)` and getters; table 0 low / 1 high, channel 0 LDR / 1 HDR). `IGain` has one gain, the
camera two.

## Design

### 1. IGain change in pyobs-core

```python
@dataclass
class GainDevice:
    label: str               # e.g. "high", "low"
    values: list[float]      # allowed gain values
@dataclass
class GainCapabilities:
    devices: list[GainDevice] = field(default_factory=list)  # list index = device index
@dataclass
class GainState:
    gain: float              # device 0, unchanged meaning (GUI keeps working)
    offset: float            # device 0
    gains: list[float] = field(default_factory=list)  # all devices by index, empty = device 0 only
    time: Time = field(default_factory=Time.now)
async def set_gain(self, gain: float, device: int = 0, **kwargs: Any) -> None: ...
async def set_offset(self, offset: float, device: int = 0, **kwargs: Any) -> None: ...
```

- `device` is an int on purpose (Tim's choice); a string would need a naming convention no module has. Precedent for
  an optional selector: `IMotion.stop_motion(device: str | None = None)`, `IMode.set_mode(mode, group="")`.
- `GainCapabilities` is published once at `open()` with `comm.set_capabilities`, as ASI does for `IMode`
  (`asicamera.py:213`). Device count = `len(devices)`. No `num_devices` method: it would duplicate the capabilities
  and cost an RPC for a value that never changes while the module runs.
- Clients treat a module without `GainCapabilities` as one device, index 0. Today no implementer publishes any.
- Every implementer raises `ValueError` for a `device` outside its capabilities. Without that, `set_gain(5,
  device=1)` on a single-gain camera lands in `**kwargs` and silently sets its only gain.
- Open: make `GainCapabilities` mandatory in the same core release? I recommend yes, all implementers change anyway.
- Open: a `values` list fits the Kepler tables; for integer ranges (ASI, QHY) it gets long, `min`/`max` may be better.
- Decided (Tim): no `IGain.version` bump, additions are compatible by convention. An old module still ignores
  `device=1` silently, so clients read `GainCapabilities` before addressing device 1. Whether old clients accept the
  extra `gains` field is **unknown** (serializer not checked), but follows the same convention.
  See `pyobs-core/specs/design/interface_versioning.md`.

### 2. Kepler mapping

| Call | Driver calls (one `_run_blocking_or_raise` closure in `_expose._start`) |
|---|---|
| `IMode.set_mode(name, "Shutter")` | stored, then `set_mode(index)` with index = shutter + 2 * (binning == 2) |
| `IBinning.set_binning(x, y)` | stored, selects the 1x1 or 2x2 mode as above (see Binning) |
| `IGain.set_gain(g, device=0)` | `set_gain_index(1, device index of the high table entry nearest to g)` |
| `IGain.set_gain(g, device=1)` | `set_gain_index(0, device index of the low table entry nearest to g)` |
| `IGain.set_offset(b, device=0)` | `set_black_level(0, b)` and `set_black_level(1, b)` (as `characterize.py`) |

- pyobs index and SDK table are swapped (the SDK lists low first). One constant with a clear comment, e.g.
  `_GAIN_DEVICES = [("high", 1), ("low", 0)]` (pyobs index -> label, SDK table).
- `GainCapabilities([GainDevice("high", <table>), GainDevice("low", <table>)])`, tables read at open. Table indices are
  not in gain order (6.2 is index 59, 11.0 is index 40, **known**, `meta.json`): lookup by value, nearest entry.
- `ModeCapabilities(modes={"Shutter": ["Rolling reset", "Global reset"]})`; `BinningCapabilities` 1x1 and 2x2 only.
- FITS header: `GAIN` = high gain, offset via `FrameSettings.offset`, own keys for SDK mode, low gain, both black
  levels. No `DET-GAIN`: e-/ADU of the merged image is not understood (**known**).
- `device` not 0 or 1 raises `ValueError`, as does `set_offset` with `device != 0` (one black level per camera).
  "Both channels" is not verified: whether the KL4040 accepts HDR is **unknown** (`characterize.py` swallows errors).
- Gain outside a table's range (high 0.4 to 16.5) raises `ValueError`; inside it rounds, the state shows the value
  used. Low gain 0.4 is rejected (unphysical fits, **known**); above 6 the low image clips at 15680 (**known**), the
  module warns but accepts. `set_offset` must be an integer in 0 to `uiBlackLevelMax` (16383), else `ValueError`.
- `GainState(gain=<high used>, offset=<black level used>, gains=[<high used>, <low used>])`.
- Order per exposure: mode, gains, black levels, image area, exposure time. Mode before gains is **known**
  (`FPROSensor_SetGainIndex` doc); whether `SetMode` resets the black level is **unknown**, so it goes after the mode.
- `set_mode` raises `InvalidArgumentError` for unknown group or name and sends `ModeChangedEvent`, as `pyobs-asi`.

### 3. Defaults and persistence

- At `open()`: read mode names (expected four, else log an error and expose them 1:1), gain tables, and current values
  (logged only). Then set defaults: `Rolling reset`, 1x1, high 16.5 (YAML `gain`), low 2.8 (YAML `low_gain`), black
  level by mode. `reset()` restores them (like ASI).
- Black level default per mode: 15680 in mode 0, 15800 in modes 1 to 3 (**known**, high image clips at zero in 2x2
  at 16.5). YAML `black_level: {0: 15680, 1: 15800, 2: 15800, 3: 15800}`. Changing shutter or binning resets the black
  level to the default of the new mode and logs it; an explicit `set_offset` holds until the next mode change.
- Persistence across power cycles is **unknown** for mode, gain and black level (the setpoint is **known** to reset),
  and so is whether mode 0, 25, 62, 15680 are firmware defaults. The design sets all values at open anyway.
- Cost of `set_mode` is **unknown**. Apply only when changed plus once after open (dirty flag), verify by read back.

### 4. Binning, window and black level per mode

- `FPROSensor_SetBinning` and `SetMode` are separate calls; the header does not say how they interact (**known**).
- `uiBinningsTableSize` is 4 bytes, one 32-bit entry (**known**, `meta.json`); its value was never read (no
  `FPROSensor_GetBinningTable` wrapper). So the advertised 3x3 and 4x4 are probably invalid (**inferred**).
- Mode 0 with `set_binning(2, 2)` gave 2048x2048 frames, low/high bias 102.8/53.3 ADU, close to mode 2's low bias of
  104.8 (**known**, `readout.jsonl`). So SDK 2x2 may be the same path as mode 2 (**inferred**, weak).
- In modes 2 and 3 after `set_binning(1, 1)`, frame size matched `get_image_area() // get_binning()` (**known**, else
  `_clean` would have raised). So either `get_binning()` reports 2x2 or the area halves; which one is **unknown**.
- Whether `set_binning(1, 1)` in mode 2 switches to 1x1, fails, or is ignored is **unknown**. Today's FITS header and
  `set_biassec_trimsec` would report 1x1 for a 2x2 frame (**known** bug risk).

Camera test (one script, camera free): per mode read binning, image area, frame size; `set_binning(2,2)` in mode 0 and
`set_binning(1,1)` in mode 2, read back mode, binning, area, frame shape; read the binning table; window with offset
in mode 2. Result decides between binning selects mode (recommended) and mode selects binning (fallback, IBinning
capabilities then list only the mode's binning).

### 5. Cross-repo order and cost

`IGain` users by grep under `/home/husser/code/pyobs` (ignoring `.venv`), in release order:
1. pyobs-core: interface, `GainState`, `GainCapabilities`, `DummyCamera`, tests (`test_reset.py`, the two
   `tests/integration` XMPP tests need checking), release. `modules/module.py` only does an `isinstance` check.
2. pyobs-asi (`asicamera.py`, `asivideo.py`), pyobs-qhyccd (`qhyccdcamera.py`, `qhyccdvideo.py`), pyobs-iagvt
   (`fibercamera.py`, `suncamera.py`; the latter forwards to the fiber camera and should forward `device`).
3. pyobs-gui: no change for device 0 (**inferred**). `camerawidget.py`/`videowidget.py` call `set_gain(v)`,
   `set_offset(v)` without device, read only `gain`/`offset`, read no IGain capabilities. `modewidget.py` reads
   `ModeCapabilities` with `comm.get_capabilities` and handles `None`, the pattern for a later low gain control.
4. pyobs-flipro, depending on the new core release.

Callers only, no change expected: `pyobs-monet/scripts/lco_morisot.py`, pyobs-web-client `CameraView.vue`/
`VideoView.vue` (whether its schema-based call copes with an extra optional parameter is **unknown**). Other camera
repos (aravis, fli, sbig, tis, v4l, zwoeaf) do not reference `IGain` (**known**). Users outside this tree: **unknown**.

### 6. Tests

pyobs-core (interface level): `set_gain`/`set_offset` default to device 0 (DummyCamera called without `device`);
`device` out of range raises `ValueError` (DummyCamera, `device=1`); client fallback treats missing
`GainCapabilities` as one device; `GainState` without `gains` still constructs.

pyobs-flipro unit tests (mock driver with four modes and the real tables): device 0 -> SDK table 1, device 1 -> table
0; nearest lookup with non-monotonic indices; range errors for gain, offset, device (incl. `set_offset(device=1)`);
capabilities "high"/"low" and `GainState.gains` at open; group/mode errors; mode change resets offset, explicit offset
holds until then; call order in `_start`; defaults, `reset()`, header keys; driver calls only on thread `flipro-sdk`.

Real camera: binning test; read back all values after `open()` and after an exposure; HDR black level channel; bias
per mode at default black level; values after a power cycle; `set_mode` timing; a full run in each mode.

## Risks and open questions

- Mode/binning interaction is the main unknown; it can produce wrong FITS binning or "Invalid image size".
- The core change is a cross-repo release for one camera; whether other cameras in use have two gains is **unknown**.
  `GainState` compatibility during rollout is open (see 1), no version bump.
- A failure on the HDR black level channel must be logged, not ignored.
- Only the merged image is read; its level jump at the plane switch is not understood, so photometry stays unvalidated.
- `read_exposure` still fails on windows narrower than the sensor (existing TODO), more likely with 2x2.
- Black level defaults were measured at -10 degC; bias shifts a few ADU with temperature (**known**, two points).

## Alternatives considered

- **Keep `IGain` unchanged, low gain as `IMode` group "Low gain"**: no core release, no changes in other repos. But
  the gain becomes a list of strings, and the generic GUI shows a mode selector instead of a number. Recommendation:
  the device index if the change goes into core anyway; the `IMode` group if the Kepler stays the only dual-gain camera.
- **Low gain (or all settings) in YAML only** (earlier version): least code, no runtime control.
- **Tim's group `Mode` with four modes**: maps 1:1 to the SDK, but mode and `IBinning` can disagree. Fallback.
- **String device names**: need a naming convention across modules, rejected by Tim. **ASI presets**: not useful.

## Implementation checklist

- [ ] Decide: mandatory `GainCapabilities`, `values` list vs. min/max.
- [ ] pyobs-core changes and release; then pyobs-asi, pyobs-qhyccd, pyobs-iagvt (signature, `ValueError`, caps).
- [ ] Camera test for mode/binning/window; decide mapping. Optional: wrapper for `FPROSensor_GetBinningTable`.
- [ ] `FliProCamera`: `IGain`, `IMode`, YAML, apply in `_start`, header, `reset()`; tests, ruff, black, pyrefly.
- [ ] Run on the camera in each mode.
