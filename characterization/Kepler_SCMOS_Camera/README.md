# FLI Kepler KL4040 (Kepler_SCMOS_Camera)

Notes that apply to every unit of this model. Measurements of one unit are in the folder named after its serial
number. Status: first measurements on one unit, mode 0 only (2026-12-13). Everything marked "inferred" still needs a
check.

## Datasheet

From `FLI_KL4040-FI_Datasheet.pdf` (FLI): GPixel GSense4040, 4096x4096, 9 um pixels, 70 ke- full well, 3.7 e- typical
read noise, 0.08 e-/s dark current at -10 degC, cooling 35 degC below ambient with air, temperature stability 0.1 degC,
rolling shutter (or rolling with global reset), USB 3.0 or optional QSFP fibre. 16 bit output is merged from two 12 bit
converters (datasheet footnote 3). The camera has no shutter.

## SDK and driver

- The camera is driven with `libflipro` (API 1.12.59) through the Cython `FliProDriver` in `pyobs_flipro`. The driver
  was extended for the characterization with mode, gain table, black level, reference rows, fan, heater power and
  `read_exposure_unpacked()`, which returns the `low`, `high` and `merged` image.
- A udev rule is needed (vendor 0f18), for example `SUBSYSTEM=="usb", ATTR{idVendor}=="0f18", MODE="0666"`. Without it
  the SDK finds no camera although `lsusb` lists it.
- Firmware 1.12.17.0, FPGA 00000032, controller 0x110 on the unit measured.
- `FPROFrame_IsAvailable` stays False without an external trigger (header: "primarily used in conjunction with an
  external trigger"). Do not poll `is_available()`. Wait for the exposure time and let `read_exposure_unpacked()` /
  `read_exposure()` block. `fliprocamera.py` and `gui.py` polled it, so every exposure timed out. Both wait for the
  exposure time now (2026-12-14).
- **All SDK calls must run on the thread that opened the camera.** If that thread has ended and another thread calls
  `stop_exposure()`, the process is killed without a message (exit code 163, signal 35 is a guess). Reproduced with
  small scripts: crash for open/start/stop in thread / main / thread and thread / thread / thread, no crash for
  thread / thread / main and main / thread / thread. The reason is inferred (the library probably signals the opening
  thread), the library was not decompiled. `FliProCamera` opened the camera in a short-lived thread per call, so it
  would have crashed at the first exposure. It runs all SDK calls on one long-lived thread now. `gui.py` makes all
  driver calls on the main thread and ran two exposures on the camera offscreen without a problem.
- Listing the devices takes 1.7 to 1.9 s and `open()` 4.1 s, so a connect needs about 6 s. The module's connect
  timeout is 30 s (the other SDK calls keep 5 s).
- Call `stop_exposure()` after every read. A 10 us exposure after a read without it failed to fetch the frame
  (probably the reason, not tested).
- The camera re-enumerates on USB after a close. An immediate reopen fails once ("Could not open camera.").
- Exposure times are rounded up to 20 us (10 us was set, 20 us reported). Readout over USB 3.0 takes 0.84 s for
  4096x4096 and 0.55 s for 2048x2048 (2x2 mode). From start of a short exposure to the unpacked frame in Python about 1.4 s passed (own timing, includes
  the unpacking), which sets the pace of the PTC and stack steps.

## Modes and gains

Four modes, all HDR, binning is part of the mode:

| Mode | Name |
|---|---|
| 0 | HDR Rolling Reset 1x1 |
| 1 | HDR Global Reset 1x1 |
| 2 | HDR Rolling Reset 2x2 |
| 3 | HDR Global Reset 2x2 |

Low and high gain each have a table of 58 entries (0.4 to 16.5, with device indices). Default: mode 0, low index 25
(2.8), high index 62 (16.5), black level 15680 (maximum 16383), black sun maximum 63. 16 pre-frame and 16 post-frame
reference rows, 8 dummy pixels, row scan time 10320 ns, 1024 bytes non-volatile storage.

## Temperatures and cooling

- `get_temperatures()` returns (ambient, base, cooler). **Ambient reads -59.875 (invalid)** on the unit measured, so
  code that uses it as ambient (warm-up target, "cooler off" setpoint) gets wrong values. The script uses
  `--ambient`, default 20 degC.
- Base is the hot side of the TEC. Cooler is the regulated temperature: it settled at the setpoint to within 0.06 degC
  at 0 and -10 degC. I treat it as the sensor temperature (the pyobs module does the same). The dark current halves
  about every 5 degC against it, which supports that (inferred).
- `get_sensor_temperature()` returns an integer that is not in degC despite the header. It follows the cooler
  temperature as `sensor = 7.95 * cooler - 171` with 4.5 counts scatter, and depends slightly on the base plate
  temperature. Unit unknown.
- There is no cooler off switch. Setting the setpoint above the cooler temperature (21 degC against 18.8 degC) still
  left 9 to 12% TEC duty. The pyobs module's "off" (setpoint at ambient plus a little) therefore does not turn the TEC
  off, and it uses the invalid ambient reading.
- The camera starts cooling to a setpoint of -10 degC by itself at power-up (from +5 to -10 degC in about 3 min,
  about 5 degC/min, up to 93% duty). Neither the driver nor the pyobs module sets a setpoint at connect. The setpoint
  does persist across close and open within one power session. It does **not** persist across a power cycle: on
  2026-12-14 the camera came up at -10 degC although it had been left at 21 degC. So -10 degC is probably the firmware
  default (inferred, the header documents nothing).
- The script ramps by 1 degC per 30 s (2 degC/min, taken from the ASI/QHY work, not from FLI documentation). No FLI
  limit has been found. The camera itself cooled at 5 degC/min.
- At -10 degC the TEC needs 77 to 90% duty with the base plate at 24 degC. At a warmer ambient it may not hold -10.

## Recommended settings (preliminary)

- High gain 16.5 (index 62) for faint targets: 0.82 e-/ADU, read noise 3.7 e-, 12 bit range about 3.4 ke-.
- Low gain 2.8 (index 25) for bright signals: 17.4 to 18.5 e-/ADU, full well 71 to 76 ke- (datasheet 70 ke-).
- Cooling to -10 degC gives the datasheet dark current (about 0.08 e-/s mean).
- Do not use the low-gain plane above gain 6 with black level 15680: its bias falls to zero and clips.
- Do not use the merged image for photometry before its linearity is understood (see the unit report).

- Modes 1 to 3: use **black level 15800**. At 15680 the high image clips at zero in the 2x2 modes at gain 16.5. Bias
  moves 1.00 ADU per black-level count, noise does not change.
- 2x2 (modes 2, 3) has 2.0 to 2.5 times the e-/ADU and about 9.5 e- read noise per binned pixel (my calculation) against
  3.7 e- in 1x1. Use it only for speed (0.55 s download), not for signal-to-noise.
- Do not use low gain 0.4 (index 1): the fits are unphysical.

The short-exposure timing is not measured reliably yet.
