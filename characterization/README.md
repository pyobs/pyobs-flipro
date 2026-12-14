# Camera characterization

Measurements of FLI cameras run with pyobs-flipro. Each camera model has its own folder with notes that apply to every
unit of that model, and one subfolder per unit, named after its serial number, with the measurements.

| Model | Units |
|---|---|
| [FLI Kepler KL4040 (Kepler_SCMOS_Camera)](Kepler_SCMOS_Camera/README.md) | [KL3201222](Kepler_SCMOS_Camera/KL3201222/README.md) |

## Layout

```
characterization/
  <model>/
    README.md          notes for the model: SDK, driver, modes, gain tables, recommended settings
    <serial number>/
      README.md        report of the measurements on this unit
      *.jsonl          raw records written by tools/characterize.py
      *.csv            the same data as tables, plus gain_fit.csv
      meta.json        camera properties as reported by the SDK, and the serial number
      images/          plots
      frames/          512x512 FITS cutouts (not kept in git)
```

## Reproduce

`tools/characterize.py` runs the measurements (no other program may use the camera, and the camera needs a udev rule
for vendor 0f18). It writes into `characterization/<model>/<serial number>/` of the connected camera. It analyses the
low, high and merged image of an HDR mode separately. With the lens capped (the camera has no shutter):

```bash
uv run python tools/characterize.py info
uv run python tools/characterize.py bias --modes 0
uv run python tools/characterize.py readout --modes 0
uv run python tools/characterize.py pixels --modes 0
uv run python tools/characterize.py temperature --modes 0
```

With the lens open, pointed at a steady, defocused light source that has warmed up:

```bash
uv run python tools/characterize.py flat --modes 0
uv run python tools/characterize.py short --modes 0
```

For modes 1 to 3 give the reference setting explicitly (the default is the state the camera is in) and use black level
15800, for example:

```bash
uv run python tools/characterize.py bias --modes 3 --mode 3 --gain-low 25 --gain-high 62 --black-level 15800
uv run python tools/characterize.py bias --modes 3 --mode 3 --gain-low 25 --gain-high 62 --black-level 15680 \
    --black-levels 15750 15800 15850 15900 16000
uv run python tools/characterize.py flat --modes 3 --mode 3 --gain-low 25 --gain-high 62 --black-level 15800
```

The `temperature` step measures every mode given in `--modes` at each temperature, so the cooler is ramped once per
temperature, not once per mode (lens cap on, black level for all modes from `--black-level`):

```bash
uv run python tools/characterize.py temperature --modes 1 2 3 --mode 1 --gain-low 25 --gain-high 62 --black-level 15800
```

The `report` step needs no camera and needs matplotlib. It redraws the plots in `images/`, writes `gain_fit.csv` and a
CSV file next to every `.jsonl` file:

```bash
uv run --with matplotlib python tools/characterize.py report --modes 0 1 2 3
```

The camera re-enumerates on USB after a close. Wait a few seconds between two runs, or the next one fails with "Could
not open camera.". Run with `--ambient <degC>` because the camera's ambient sensor is invalid (see the model notes).
The SDK writes trace logs to `FLILogs/` in the working directory.
