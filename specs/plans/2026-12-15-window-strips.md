# Plan: Image windows on the Kepler KL4040, read the full frame and crop

Status: implemented on branch window-crop, checked on the camera, not committed

Repos: pyobs-flipro

Tracks: none

## Decision

`FliProKL4040Camera` and the GUI always read the full sensor and cut the window out of the frame in software
(`kl4040.window_crop`). The first version of this plan read full-width strips (rows by hardware, columns by software).
The strip measurements below made that not worth it. Plain `FliProCamera` (other FLI models) keeps sending the window
to the camera.

Labels: **known** = measured on KL3201222 on 2026-12-15 with the bare driver (and one libusb log) or read in code,
**inferred** = my conclusion, **unknown** = not tested.

## Problem (known)

- A window narrower than the sensor (4096 columns) can be read once. After that every read fails ("Could not fetch
  frame") until the camera is closed and opened again (about 20 s). Stopping the exposure, waiting, setting the mode
  again, other exposure times and retries do not help. This was seen with 17 test windows in modes 0 and 2.
- libusb log (`LIBUSB_DEBUG=4`): for a 2048x2048 window the image read succeeds, then the 384 byte metadata read gets
  EOVERFLOW (-75), then EPROTO (-71), and the next exposure fails at its first read.
- **Inferred**: for narrow windows the camera sends more or differently laid out data than the SDK's frame size says,
  and the USB stream stays out of step until the device is reopened. SDK or firmware is **unknown** (liblibflipro.so
  2.1.4 is closed source, not decompiled).
- The old TODO in `fliprodriver.pyx` said the read fails on narrow windows. It fails on the read after.

## Why not full-width strips (known)

Strips of 10 ms exposures, 4 reads per height, modes 0 to 3, top at row 1000:

- Read time (exposure, readout, transfer): full frame 0.9 to 1.0 s in 1x1 and 0.6 s in 2x2. A 100 row strip takes
  0.5 to 0.56 s. There is a floor of about 0.5 s, so strips save about 0.4 s in 1x1 and about 0.1 s in 2x2.
- Strips of 100 rows or more read correctly in every mode. Smaller ones fail unpredictably: 16 and 8 rows in modes 0
  and 1, 4 binned rows in mode 2, 32 and 16 binned rows in mode 3 (and once only on the fourth read). A failed read
  takes 10 s (timeout) and a full frame reads fine afterwards, the camera is not stuck.
- 4 reads per height cannot show that 100 rows is safe, so a minimum strip height would have been a guess.

If the 0.4 s per windowed 1x1 exposure matters (fast guiding), strips of at least 256 rows can be added later.

## Design

- `kl4040.window_crop(window, binning, sensor)` returns the window the image shows and the rows and columns of the full
  binned frame. It raises `ValueError` for an empty window or one outside the sensor. In 2x2, left and top are rounded
  down to the binning, width and height are floored (at least one binned pixel), so odd offsets give a window that is
  up to one binned pixel smaller than asked for.
- `FliProCamera._hardware_window(window, binning)` returns (area sent to the camera, window of the image, crop). The
  base class returns the window unchanged and no crop. `FliProKL4040Camera` returns the full frame, the delivered
  window and the crop. `_expose` sends the area, crops after `read_exposure` (a copy, so the full frame is freed) and
  writes the delivered window to the header (`XORGSUBF`, `YORGSUBF`).
- `FliProKL4040Camera.set_window` raises `ValueError` for a window outside the sensor and otherwise stores it. The
  `IWindow` state keeps what was asked for, the header shows what the image has.
- GUI: for a KL4040 `_expose_clicked` sends the full sensor, crops the frame and passes the delivered window to
  `make_header`.
- `tools/mock_driver.py` knows the image area (frame shape) and breaks after a read with a narrow window until it is
  opened again, like the camera. The TODO in `fliprodriver.pyx` and the docstring in `tools/characterize.py` say what
  was measured.

## Tasks

- [x] Camera test with the bare driver: 17 windows in modes 0 and 2, recovery tests, libusb log, strips in modes 0 to 3.
- [x] `window_crop`, hook, `set_window`, GUI, mock driver, comments, CHANGELOG, tests (111 pass, ruff, black, pyrefly).
- [x] Camera check through the module (2026-12-15): 1x1 windows 1000x800 (3 reads) and 64x64 (2 reads), 2x2 odd window
      (3 reads), full frames in between and after, all correct. A window outside the sensor is refused.
- [ ] Commit and push after review.

## Risks

- Windowed exposures cost the full frame readout (0.4 s more than a strip in 1x1, known). Exposure times are not
  affected.
- Other FLI models still send the window to the camera. If they share the problem, they break after one narrow window.
  **Unknown**, they were not tested.
- An SDK or firmware update may fix the narrow window. The full frame read keeps working then.
- The camera test was done on one KL4040 (KL3201222), with one SDK version.

## Not done

- A bug report to FLI with the libusb log (`usb.err`, the 2048x2048 window followed by a second read). Tim decides.
- `specs/index.md` lists only the 2026-08 plan, the 2026-12-14 plan is not in it either, so this one is not added.
