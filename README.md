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

For a Kepler KL4040 use *FliProKL4040Camera*, which adds control of shutter mode (*IMode*), the two gains and the black
level (*IGain*) with the options *gain* (high gain, 16.5), *low_gain* (2.8) and *black_level* (per SDK mode).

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
