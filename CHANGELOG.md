# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Entries for releases before this file existed were generated from commit subjects.

## [Unreleased]

### Changed

- `FliProKL4040Camera` only sends mode, gains and black levels that differ from what the camera has. Setting the same
  binning or mode again no longer sends `set_mode` with the next exposure. A new mode still sends everything, because it
  resets gains and black levels. After a failed send, or a (re)connect, everything is sent again.
- The errors of the driver setters (`Could not set mode.` and the like) now include the SDK return code.

## [2.5.1] - 2026-12-16

- `FliProCamera` published `ICooling.enabled = False` after a restart of the module while the cooler was already on (the
  camera keeps its setpoint, the ramp has nothing to write, so the module never switched the flag on). The state now
  uses the same rule as the ramp: on if the module switched cooling on, or the setpoint is below the off temperature.

## [2.5.0] - 2026-12-16

### Added

- FITS header cards `DET-GAIN`, `DET-RON` and `DET-SATU` for the merged image at the default gains (1x1: 1.0 e-/ADU,
  3.75 e-, 72000 e-; 2x2: 2.45 e-/ADU, 9.5 e-, 146000 e-, measured on KL3201222 at -10 degC). Other gains get no
  values, they were not measured.
- `FliProKL4040Camera` has one black level per gain: `set_offset(offset, device)` sets the black level of the high
  gain image (device 0) or of the low gain image (device 1), and the published `GainState` has the new `offsets`. The new
  option `black_level_low` sets the default of the low gain image per SDK mode (default: the same as `black_level`).
  The black level of the low gain image moves the step of the merged image at the gain switch by about 17 ADU per ADU,
  so 2x2 needs a level of its own to remove it (issue #88). The GUI has a second spin box.
- FITS header card `FLI-BLKL` with the black level of the low gain image.

### Changed

- The default black level of mode 1 (global reset, 1x1) is 15680 instead of 15800, which removes the step of the merged
  image in 1x1. **Bias and flat calibrations of mode 1 are no longer valid.**
- `FLI-BLK` is the black level of the high gain image (before: of both).
- `set_offset(offset)` for device 0 does not change the low gain image any more.
- `GainState.offsets` has the two black levels, before it had the one shared level twice (2.4.0).

## [2.4.0] - 2026-12-16

- `FliProKL4040Camera` publishes the black level for both gain devices in `GainState.offsets`, needs pyobs-core 2.42.0.

## [2.3.2] - 2026-12-15

- `FliProKL4040Camera` and the GUI read the full sensor and cut the window out of the frame. A window narrower than the
  sensor can be read once, then every read fails (`Could not fetch frame`, `LIBUSB_ERROR_OVERFLOW` and `PROTO` in the
  libusb log) until the camera is closed and opened again, so any window used to break the camera for the next
  exposure. The header shows the window that the image has. In 2x2, odd offsets are rounded down to the binning.
  `set_window` raises `ValueError` for a window that is not inside the sensor. Other camera models keep sending the
  window to the camera.
- `FliProCamera` publishes the `ICooling` and `ITemperatures` state at the end of `open()`. The module logged an error
  at every startup because both states only came with the first run of the polling task.

## [2.3.1] - 2026-12-15

- The GUI has the KL4040 settings (mode, gains, black level) and shares the helpers with `FliProKL4040Camera`
  (`pyobs_flipro/kl4040.py`).
- The GUI sends the window in sensor pixels. It sent the window of a full-frame 2x2 exposure in binned pixels, so the
  camera got a quarter-sensor window and failed every exposure after the first one.
- `read_exposure` frees its buffers when the fetch or the size check fails.
- The GUI writes the cooler temperature to `DET-TEMP` too (it used the raw sensor reading, which is not in degC on the
  Kepler KL4040).

## [2.3.0] - 2026-12-14

- New class `FliProKL4040Camera` for the Kepler KL4040 (`class: pyobs_flipro.FliProKL4040Camera`), which refuses other
  camera models (`uiDeviceType`) and adds `IMode`, `IGain` and 1x1/2x2 `IBinning`: group `Shutter` (`Rolling reset`,
  `Global reset`), binning picks the SDK mode, `set_gain` with `device` 0 (high gain, default 16.5) or 1 (low gain,
  default 2.8, `low_gain` option), `set_offset` sets the black level (`black_level` option per SDK mode, defaults
  15680 in mode 0 and 15800 in modes 1 to 3). A new mode brings its default black level. The FITS header gets `GAIN`,
  `OFFSET`, `FLI-MODE`, `LOWGAIN` and `FLI-BLK`. It publishes `GainCapabilities` (high and low gain values) and
  `GainState.gains`. Needs pyobs-core 2.41.0.
- `FliProCamera` stays generic and has two hooks (`_on_connected`, `_exposure_setup`) for camera models.
- Fixed the CCD temperature in the FITS header (`DET-TEMP`). `FliProCamera` took it from `FPROCtrl_GetSensorTemperature`,
  which is not in degC on the Kepler KL4040 (-242 at a setpoint of -10 degC). It now uses the cooler temperature from
  `FPROCtrl_GetTemperatures`, which is what the setpoint controls and what `ITemperatures` already reported.

## [2.2.0] - 2026-11-17

- The GUI writes a FITS header into the frames it saves (it was empty). `FliProCamera` and the GUI build the header
  cards with `make_frame_header` from pyobs-core, so key names and comments are the same everywhere. Needs pyobs-core
  2.28.0.
- Closing the camera warms up first (pyobs-core `CoolingRampMixin`). The time limit `cooling_close_timeout` is now estimated from the current setpoint and `cooling_rate_warm` instead of a fixed 300 s, so a deeply cooled camera is warmed up completely before it is closed. Needs pyobs-core 2.28.0.

## [2.1.1] - 2026-11-16

- Switching cooling off sets the camera to the off temperature (20 degC by default) or, if the sensor is warmer than
  that, to just above the sensor, so that the cooler does not keep cooling below ambient. A setpoint below the off
  temperature counts as cooler on, also after a restart of the module, so that switching it off warms up first.
  Errors when polling the cooling status are logged (once, until it works again) instead of being ignored. Needs
  pyobs-core 2.27.0.

## [2.1.0] - 2026-11-16

- `FliProCamera` ramps the cooling setpoint with pyobs-core's `CoolingRampMixin` (needs pyobs-core 2.24.0).
  `set_cooling` returns at once and the setpoint is stepped in the background, including warming up before cooling
  is disabled (the camera is then set to 20 degC, as before). Rates and step are set with `cooling_rate_warm`
  (default 1 degC/min), `cooling_rate_cool` (default 2 degC/min) and `cooling_ramp_step`. Before, the setpoint was
  set in one step.
- `set_cooling` without a camera driver no longer raises, the error now shows up when the ramp writes to the camera.

## [2.0.6] - 2026-10-04

- Put the email on the copyright line of `LICENSE`, so that GitHub detects the MIT license.
- Dependency updates.

## [2.0.5] - 2026-10-04

- Added `CONTRIBUTING.md` and this changelog, and the readme and project URLs to the package metadata.
- Dependency updates.

## [2.0.4] - 2026-09-28

- Maintenance release (dependency and metadata updates only).

## [2.0.3] - 2026-09-28

- Add IResettable.full_reset() override, moving cooling setup out of open()
- Add CLAUDE.md entry point pointing to specs/ conventions and tooling

## [2.0.2] - 2026-09-03

- Add DET-TBAS (base-plate temperature) FITS header (#872)

## [2.0.1] - 2026-09-01

- Maintenance release (dependency and metadata updates only).

## [2.0.0] - 2026-08-26

- Require stable pyobs-core>=2.0.0
- Remove stale poetry.lock; project now uses uv.lock
- ci: retrigger checks (pyrefly runner hung on apt step)
- Release the GIL around libflipro calls
- Gate auto-merge on the PR author, not the event actor
- Enable Dependabot auto-merge for patch/minor updates
- Camera driver/GUI split: fix abort, get_api_version, exception handling, open leak, locking (#35)
- tests: assert comm.set_state call shape in window/binning tests
- fliprocamera: defer native driver import to TYPE_CHECKING
- Add baseline test suite and CI (pytest, pyrefly), grouped Dependabot
- Disable uv cache in publish job (no deps installed there to cache)
- Pin cibuildwheel action to v4.2.0 (bare @v2 tag doesn't exist upstream)
- Build and publish manylinux wheels via cibuildwheel, include Python 3.14
- Upgrade uv.lock to clear open Dependabot alerts
- Require pyobs-core>=2.0.0.dev48
- Add dependabot.yml, targeting develop for PRs
- Run FLIPRO SDK calls through a background thread instead of the event loop
- Restore Sphinx documentation
- Rewrite README for uv-based install, config docs, and GUI
- Use pyobs-core[gui] extra instead of separate Qt packages
- Use `--no-sync` flag in Ruff GitHub workflow.
- install libcfitsio-dev libusb-1.0-0-dev
- pypi workflow to uv, and added ruff workflow
- Remove `DEVELOPMENT.md` migration guide for pyobs 2.0
- Add GUI support for FLIPRO camera with PySide6 and qasync
- Add ITemperatures interface, cooling polling task, and full-frame support to FliProCamera
- Replace flake8 with ruff in pre-commit configuration
- Transition pyobs-flipro to Scikit-Build and update dependencies for pyobs-core 2.0 compatibility.
- Add DEVELOPMENT.md documentation for pyobs 2.0 migration
- back to poetry for building cython...
- new lock file

## [1.2.0] - 2025-07-07

- migrated to uv
- datetime.utcnow() to datetime.utc(timezone.utc)

## [1.1.5] - 2024-04-21

- log format

## [1.1.4] - 2024-04-21

- debug logging

## [1.1.3] - 2024-04-21

- debug logging

## [1.1.2] - 2024-04-21

- debug logging

## [1.1.1] - 2024-04-21

- debug logging

## [1.1.0] - 2024-04-21

- add cooling

## [1.0.4] - 2024-04-21

- added list_binnings

## [1.0.3] - 2024-04-21

- numpy support

## [1.0.2] - 2024-04-21

- fixed import

## [1.0.1] - 2024-04-21

- python 3.11
- don't open shutter for darks etc
- add packages
- added setup.py

## [1.0.0] - 2023-01-22

- added pypi action
- refactored expose method
- added license
- everything seems to be working, except windowing with smaller widths
- added file
- testing
- module working
- finishing up module
- capabilities
- window and binning
- working on module
- added is_available
- temps and cooling
- taking images workd
- expose
- image area and exposure time
- basic functionality works
- working on wrapper
- replaced static libflipro library with dynamic one
- initial
- first commit
