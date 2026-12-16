FLIPRO module for *pyobs*
=========================

This is a [pyobs](https://www.pyobs.org) module for FLI PRO cameras.


System dependencies
--------------------
On Debian/Ubuntu:

    sudo apt-get install libcfitsio-dev libusb-1.0-0-dev


Install *pyobs-flipro*
------------------------
Clone the repository:

    git clone https://github.com/pyobs/pyobs-flipro.git
    cd pyobs-flipro

Install it with [uv](https://docs.astral.sh/uv/):

    uv sync

Alternatively, with plain `venv`/`pip`:

    python3 -m venv .venv
    source .venv/bin/activate
    pip install .


Configuration
-------------
The *FliProCamera* class is derived from *BaseCamera* (see *pyobs* documentation) and adds a single new parameter:

    setpoint:
        The cooling temperature setpoint in degrees Celsius.
    cooling_rate_cool, cooling_rate_warm, cooling_ramp_step:
        The setpoint is changed in steps, by default 2 degC/min when cooling down and 1 degC/min when warming up
        (cooling is disabled only after warming up). See *CoolingRampMixin* in *pyobs-core*.

For a Kepler KL4040 use *FliProKL4040Camera*, which adds control of shutter mode (*IMode*), the two gains and their
black levels (*IGain*) with the options *gain* (high gain, 16.5), *low_gain* (2.8), *black_level* (black level of the
high gain image per SDK mode) and *black_level_low* (black level of the low gain image per SDK mode, by default the same
as *black_level*). IGain device 0 is the high gain with the offset of the high gain image, device 1 the low gain with
the offset of the low gain image. The black level of the low gain image moves the step of the merged image at the gain
switch by about 17 ADU per ADU (see `characterization/Kepler_SCMOS_Camera/KL3201222/README.md`). In 1x1 the defaults
(15680 on both) leave no step, in 2x2 about 15605 for the low gain image with the default 15800 for the high gain image
did on one camera (KL3201222, -10 degC, mode 2, mode 3 not measured):

    class: pyobs_flipro.FliProKL4040Camera
    black_level_low: {2: 15605, 3: 15605}

A basic module configuration would look like this:

    class: pyobs_flipro.FliProCamera
    name: FLIPRO camera
    setpoint: -20.0


GUI
---
For testing a camera without a full *pyobs* setup, install the optional `gui` extra:

    uv sync --extra gui

and run:

    uv run flipro-gui


Dependencies
------------
* [pyobs-core](https://github.com/pyobs/pyobs-core) for the core functionality.
* [Astropy](http://www.astropy.org/) for FITS file handling.
* [NumPy](http://www.numpy.org/) for array handling.
