# FLI Kepler KL4040, serial KL3201222

Measured with `tools/characterize.py`. 2026-12-13: mode 0 (HDR Rolling Reset 1x1), black level 15680. 2026-12-14: bias,
black-level sweep and flats for modes 1 to 3, black level 15800 for the flats. USB 3.0 (SuperSpeed). Notes on the model: [../README.md](../README.md). Raw records are in the `*.jsonl` files, tables in the
`*.csv` files, plots in `images/`, the gain fit in `gain_fit.csv`. ADU values are 12 bit for the `low` and `high` image
and 16 bit for `merged`. In the HDR modes each pixel is read through two 12-bit converters, one at the low and one at
the high gain: `low` and `high` are those two images, `merged` is the 16-bit image the SDK builds from them (probably
switching from high to low where high saturates, inferred, not documented). Cooler temperature is the third value of `get_temperatures()`.

## Summary

| Quantity | Result | Datasheet |
|---|---|---|
| Read noise, high gain 16.5 | 3.70 to 3.76 e- (0.82 e-/ADU) | 3.7 e- typical |
| Full well, low gain 2.8 | 71 to 76 ke- (17.4 to 18.5 e-/ADU) | 70 ke- |
| Dark current, -10 degC (300 s, high image, mean) | about 0.08 e-/s (median about 0.04) | 0.08 e-/s |
| Dark current halves every | 4.9 degC (+10 to 0), 5.1 degC (0 to -10) | |
| Shortest exposure | 20 us | |
| Download, 4096x4096 / 2048x2048 | 0.84 s / 0.55 s | |
| Pixels with noise above 2x median | 0.46% (5 pixels above 5x, of 16.8 million) | |

The dark current in electrons used 0.82 e-/ADU from other settings, because the fit at the setting of the dark frames
(low 25, high 62) failed at the time. It works since 2026-12-14 (see "Mode 0 flat with a high image ladder"): 0.833 e-/ADU.

## Bias

`bias.jsonl`: 12 settings, lens capped, cooler at -10 degC. Mean level / noise (std) in ADU.

![Bias level, read noise and clipping per setting](images/bias.png)

| Low gain (index) | High gain (index) | low | high | merged |
|---|---|---|---|---|
| 2.8 (25) | 0.4 (1) | 71.5 / 2.51 | 155.9 / 1.28 | 127.3 / 1.02 |
| 2.8 (25) | 2.4 (21) | 63.1 / 2.54 | 158.5 / 1.60 | 129.4 / 1.33 |
| 2.8 (25) | 4.4 (41) | 62.9 / 2.51 | 160.1 / 1.97 | 130.7 / 1.60 |
| 2.8 (25) | 6.2 (59) | 64.3 / 2.64 | 159.0 / 2.33 | 129.8 / 1.90 |
| 2.8 (25) | 11.0 (40) | 66.8 / 2.06 | 144.6 / 3.46 | 117.9 / 2.86 |
| 2.8 (25) | 16.5 (62) | 68.1 / 2.02 | 99.7 / 4.52 | 82.3 / 3.73 |
| 0.4 (1) | 16.5 (62) | 72.0 / 2.56 | 99.5 / 4.53 | 82.1 / 3.74 |
| 2.4 (21) | 16.5 (62) | 69.3 / 1.94 | 99.5 / 4.52 | 82.1 / 3.74 |
| 4.4 (41) | 16.5 (62) | 60.6 / 2.36 | 100.2 / 4.51 | 82.7 / 3.72 |
| 6.2 (59) | 16.5 (62) | 46.0 / 2.57 | 100.8 / 4.52 | 83.2 / 3.73 |
| 11.0 (40) | 16.5 (62) | 5.5 / 3.38 | 100.9 / 4.52 | 83.2 / 3.73 |
| 16.5 (62) | 16.5 (62) | 0.0 / 0.77 | 102.4 / 4.52 | 84.5 / 3.72 |

- The low image bias falls with low gain. At 11.0, 31% of its pixels are clipped at zero, at 16.5 99.97%. At black
  level 15680 the low image is unusable above about gain 6. Black-level sweep: see the modes 1 to 3 section.
- The high image bias drops from about 156 to about 100 ADU above gain 6.
- The low image bias changes by a few ADU when only the high gain changes (63 to 72). Cause unknown, drift not excluded.
- The merged image uses a different ADU scale. Its numbers do not compare to the other two.

## Modes 1 to 3: bias and black level (2026-12-14)

`bias.jsonl`, lens capped. Low 2.8 and high 16.5 unless noted. Mean level / noise (ADU) at black level 15680. The
first 36 records were taken while the cooler was still ramping (-4 to -10 degC), the last ones at -10 degC.

| Mode | low | high | merged |
|---|---|---|---|
| 1 (global reset 1x1) | 67.8 / 1.87 | 19.6 / 4.50 | 15.8 / 3.76 |
| 2 (rolling 2x2) | 104.8 / 2.15 | 0.0 / 0.18 (100% clipped) | 0.0 / 0.13 |
| 3 (global reset 2x2) | 104.9 / 2.08 | 0.0 / 0.07 (100% clipped) | 0.0 / 0.05 |

In the 2x2 modes the high image clips at zero at high gain 16.5 and black level 15680, so noise cannot be measured
there. At high gain 2.4 to 11.0 it does not clip (mode 3: 80 to 44 ADU, noise 1.6 to 3.6 ADU). At low gain 11.0 and
16.5 in mode 1 the low image clips (27% and 100%), in modes 2 and 3 it does not (126 to 130 ADU, noise 4.3 to 5.7).

Black-level sweep (low 2.8, high 16.5, -10 degC), high image mean / noise in ADU:

| Black level | Mode 1 | Mode 2 | Mode 3 |
|---|---|---|---|
| 15680 | 19.6 / 4.50 | 0.0 / 0.18 | 0.0 / 0.07 |
| 15750 | 89.8 / 4.51 | 48.6 / 4.79 | 44.3 / 4.63 |
| 15800 | 139.8 / 4.50 | 98.7 / 4.70 | 94.2 / 4.63 |
| 15850 | 190.0 / 4.51 | 148.7 / 4.62 | 144.2 / 4.70 |
| 15900 | 239.9 / 4.51 | 198.6 / 4.63 | 193.9 / 4.63 |
| 16000 | 339.8 / 4.51 | 298.7 / 4.64 | 294.0 / 4.66 |

- The bias moves by 1.00 ADU per black-level count in the low and high image (merged about 0.83). Noise does not
  depend on the black level (high image 4.5 ADU in 1x1, 4.6 to 4.8 ADU in 2x2).
- **Black level 15800 puts the high image at 94 to 140 ADU in modes 1 to 3.** I used it for the flats. Mode 0 stays at
  15680 (high bias 100 ADU).
- High image noise at gain 16.5: 4.5 ADU in 1x1 and 4.6 to 4.8 ADU in 2x2 (about 9.5 e- per 2x2 pixel with 2.05
  e-/ADU, my calculation, against 3.7 e- in 1x1).
- The first sweep run used the wrong mode (a script bug: `--mode` was ignored in `bias`, see the open points). Those
  records were removed from `bias.jsonl`; the 21 sweep records here are from the fixed run.
- The bias level shifts by a few ADU between -5 and -10 degC (compare the two mode 1 rows at 2.8/16.5: 24.3 at
  -4.75 degC, 19.6 at -10 degC). Inferred from two points.

## Black level per channel (2026-12-14)

`blackchan.jsonl` (`blackchan` step, 2 bias frames per setting, low 2.8, high 16.5, -10 degC, lens capped): one of the
two black level channels (0 = LDR, 1 = HDR) is varied from 15000 to 16200 in steps of 200, the other stays at 15800.

**Correction (2026-12-16):** in the "LDR varied" column the tool did not keep the HDR channel at 15800. `Camera.apply`
sets the HDR channel to the same value as `black` when `black_hdr` is not given, and `run_blackchan` only set `black_hdr`
for the HDR rows. So that column moved **both** channels together. Alone, channel 0 moves only the low image (measured
2026-12-16, see "Merged image: switch and step"). The rows below are unchanged, only the reading of the column differs.

Mode 0, mean level in ADU (low / high image):

| Level | both channels varied (not LDR alone, see above) | HDR varied (LDR 15800) |
|---|---|---|
| 15000 | 0.0 / 0.0 | 188.1 / 0.0 |
| 15200 | 0.0 / 0.0 | 188.1 / 0.0 |
| 15400 | 0.0 / 0.0 | 188.1 / 0.0 |
| 15600 | 0.0 / 0.0 | 188.1 / 0.0 |
| 15800 | 188.1 / 144.9 | 188.1 / 144.7 |
| 16000 | 388.1 / 344.8 | 188.1 / 344.6 |
| 16200 | 588.1 / 544.8 | 188.1 / 544.6 |

Mode 2, mean level in ADU (low / high image):

| Level | both channels varied (not LDR alone, see above) | HDR varied (LDR 15800) |
|---|---|---|
| 15000 | 0.0 / 0.0 | 225.3 / 0.0 |
| 15200 | 0.0 / 0.0 | 225.3 / 0.0 |
| 15400 | 0.0 / 0.0 | 225.3 / 0.0 |
| 15600 | 25.3 / 0.0 | 225.3 / 0.0 |
| 15800 | 225.3 / 99.6 | 225.3 / 99.6 |
| 16000 | 425.4 / 299.7 | 225.3 / 299.6 |
| 16200 | 625.4 / 499.7 | 225.4 / 499.6 |

- The bias level of every image that responds rises 1 ADU per ADU of black level.
- Channel 1 (HDR) moves only the high image. The low image stays at 188.1 ADU (mode 0) and 225.3 ADU (mode 2).
- Channel 0 (LDR) moves the low image only (measured 2026-12-16 with the HDR channel kept at 15800: the high image bias
  stays at 153 ADU in mode 0 and 107 ADU in mode 2 while the low image bias rises 1 ADU per ADU). The earlier reading
  that LDR also moves the high image came from the tool setting both channels, see the correction above.
- At 15600 and below the high and merged images are clipped to zero for either channel. The low image is clipped at LDR 15600
  in mode 0 (mean 0.0), not in mode 2 (mean 25.3 ADU).
- Read noise does not depend on the level (low 1.8 ADU, high 4.5 ADU), apart from 4.8 to 5.1 ADU in the mode 2 high image
  at 16000 and above (2 frames only, not repeated).
- Only modes 0 and 2 were measured, modes 1 and 3 were not. At 15800 on both channels the high image is
  not clipped in either mode.

## Merged image: switch and step (2026-12-15 and 16)

Measured on the camera with `merge/grab.py`, `scan.py` and `scan2.py` (scratch scripts, not in `tools/`; every 8th pixel
of the frames, 20 exposures around the switch per setting, 17 to 21 million pixels per mode, low 2.8, high 16.5, black
15800 on both channels unless stated). The cooler was at 5 degC to -10 degC (not the -10 degC of the other series),
which should not matter for a digital effect, but was not checked. The first run had the door of the dark room open
(about 8 times more light), the others had it closed. The numbers do not depend on the light level. A third scan
(`scan3.py`, 2026-12-16, same camera installed at the telescope host, cooler at -10 degC, light of the open mirror covers,
about 12000 ADU/s in the high image in 1x1 and 19000 to 20000 ADU/s in 2x2) is described under "Both channels at the same
level". Results of the scans: `merge_step_ldr.json` (`scan2.py`) and `merge_step_both.json` (`scan3.py`).

- **The camera switches per pixel at 3800 ADU of the high image.** Pixels on the faint side reach at most 3800 ADU in
  the high image, pixels on the other side start at 3801. It is the same in modes 0 and 2, at every exposure time and
  for every black level tested. Below it `merged = 0.830 (high - bias) + merged bias` with no offset (0.830 is the scale
  of the merged image to the high image; merged bias 126 ADU in mode 0 and 88 ADU in mode 2).
- **The merged image has a step at the switch.** Above it the merged value is higher than the line of the faint side
  continued with the signal taken from the low image (scaled to the high image with 20.7 in mode 0 and 17.6 in mode 2,
  fitted on pixels below the switch): **+1950 ADU in mode 0** (the same to 1% up to 2 times the signal) and **+3230 ADU
  in mode 2** (it grows to about +3600 ADU at 2 times the signal, see the slope note below). With the e-/ADU of the merged image (1.0 and 2.45, see
  below) that is about 2.0 ke- in mode 0 and about 7.9 ke- in mode 2 (inferred, the e-/ADU of the high part was used).
  The merged image has no values between about 3150 and 5100 ADU (mode 0) and about 3100 and 6290 ADU (mode 2).
- **The step follows the black level of the low channel.** With the HDR channel at 15800, lowering channel 0:

| LDR black | low image bias (mode 0 / 2) | step mode 0 (ADU) | step mode 2 (ADU) |
|---|---|---|---|
| 15800 | 190 / 230 | +1950 | +3230 |
| 15760 | 150 / 190 | +1280 | +2550 |
| 15720 | 109 / 150 | +600 | +1870 |
| 15680 | 70 / 110 | -80 | +1190 |
| 15640 | 30 / 70 | -240 (-770 at the higher signals) | +520 |
| 15600 | 0 (clipped) / 30 | -230 (-900) | -160 (-60) |

  The step changes by 16.9 ADU per ADU of black level in both modes. The same 16.9 is the slope of the merged image
  against the low image above the switch in the flat series (`flat.jsonl`, 16.9 to 17.0 in modes 0 to 3). Inferred: the
  merge multiplies the low image including its bias by about 16.9 without subtracting the bias. The step crosses zero at an LDR black level
  of about 15685 in mode 0 and about 15605 in mode 2, where the low image bias is about 70 and 35 ADU (read noise 1.8
  ADU). At those settings the step is below about 100 ADU, 4% of the default. At 15640 in mode 0 the two estimates of the
  step (at 3850 to 4000 and at 4400 to 5500 ADU on the high scale) disagree by 530 ADU, not understood.
- **Slope note (inferred):** the factor 16.9 is the same in all modes, but the low-to-high scale from the pixels below the
  switch is 20.7 (mode 0) and 17.6 (mode 2), which with the 0.830 of the merged image gives 17.2 and 14.6 merged ADU
  per low ADU. In mode 0 that agrees with 16.9 (the step is constant to 1%). In mode 2 the merged image rises about 16%
  faster above the switch than below it for the same light, so there the merged image is not linear across the switch
  even without the step. This matches the 1.21 to 1.29 slope ratios of the earlier 2x2 flat fits. Not checked
  independently of the low image (for example with a known light ratio).
- **The black level of the high channel hardly changes it.** Raising channel 1 from 15800 to 16200 changes the step by
  -360 ADU in mode 0 and -450 ADU in mode 2 (1 ADU per ADU at the most).
- **Not measured:** the low channel alone in modes 1 and 3, other gains, other temperatures, the noise and stability of the
  merged image above the switch with the low black level lowered (the low image bias is multiplied by 17 there), and
  whether the step is the same in every pixel (only statistics over all pixels, no map). The module can set the
  low channel alone (`black_level_low` option, `set_offset(..., device=1)`) since the version after 2.3.2, not yet tried
  on the camera.
- **Consequence for photometry (inferred):** pixels above the switch (merged about 3.1 ke- in 1x1, 7.6 ke- in 2x2) are
  too bright by the step in the merged image, **at black levels where the step is not zero** (see below: not mode 0 at its
  built-in default 15680). A sky level at the switch gives a two-level background. The high image alone is not affected
  up to its saturation.

### Both channels at the same level (2026-12-16)

`scan3.py`, low 2.8 / high 16.5, both black level channels set to the same value, step in merged ADU (two estimates, at
3850 to 4000 and at 4400 to 5500 ADU of the high scale; one number where one was not computed). The values at 15800 are
the defaults of modes 1 to 3 in `kl4040.DEFAULT_BLACK_LEVELS`, 15680 is the default of mode 0.

| Mode | 15800 | 15680 | 15640 | 15620 |
|---|---|---|---|---|
| 0 (rolling 1x1) | +1950 | **+26 / +20** | -115 / -626 | not run |
| 1 (global 1x1) | +1960 | **+19 / +15** | not run | not run |
| 2 (rolling 2x2) | +3230 / +3330 | +1300 / +1420 | +670 / +770 | +355 / +460 |
| 3 (global 2x2) | +3250 / +3370 | +1310 / +1435 | +663 / +785 | +340 / +460 |

- **Mode 0 at its built-in default (15680 on both channels) has no step** (about +25 ADU, less than 2% of the 15800
  value). At 15640 the two estimates disagree by 510 ADU, so a lower level is not usable.
- **Mode 1 at 15680 has none either.** Its default is 15800 and gives +1960 ADU. The earlier estimate of +1310 to +1340
  ADU from the flat series (`flat.jsonl`, mode 1) was too low, its merged fits are poor (slope ratio 1.04 between the two
  parts). `DEFAULT_BLACK_LEVELS[1]` is 15680 since the version after 2.3.2 to remove the step in 1x1. Not tested in the module.
- **In 2x2 the step does not vanish with a common level.** At 15680 on both channels it is still +1300 to +1530 ADU, and
  the high and merged image are already clipped in mode 2 (bias 0.0 ADU) and nearly clipped in mode 3 at 15620 (high
  bias 6 ADU). The step only reaches zero with the low channel alone at about 15605 and the high channel at 15800
  (see the table above). The 2x2 modes therefore need a separate low channel level in the module (option `black_level_low`, no built-in default).
- **Stored state of the camera:** on opening at the telescope host (before the module set its own values) the camera
  reported mode 3, gains 25 / 62 (low 2.8, high 16.5) and black level 15660. Opened again after a test in mode 0 it
  reported mode 0 and 15680. The black level seems to be stored per mode (15660 for mode 3, 15680 for mode 0), which
  was not checked.

## Dark frames (2026-12-16)

Through the module (`FliProKL4040Camera`) on the telescope host, cooler at -10 degC, merged image, gains 16.5 / 2.8,
mirror covers closed. Results: `dark_frames.json` (median, mean, robust sigma, percentiles, pixel counts above the median
and a 64 x 64 pixel block range per frame). The first series was taken with the lights around the camera on, the second
with them off.

| Frame | Merged median | Rate above the bias | Pixels more than 1000 ADU above the median |
|---|---|---|---|
| 1x1, 2 ms (bias) | 17 | | 2 |
| 1x1, 60 s, lights on (3 frames) | 1294 to 1331 | 21.3 to 21.9 ADU/s | about 16700 |
| 1x1, 300 s, lights on | 6544 | 21.8 ADU/s | about 275000 |
| 1x1, 60 s, lights off (2 frames) | 73, 70 | 0.9 ADU/s | about 16600 |
| 2x2, 60 s, lights on (low black level 15605, 2 frames) | 2149, 2186 | about 35 ADU/s | 6100 to 7100 |

- **The lights were the leak:** with the lights on the signal was linear in the exposure time (60 s and 300 s give the
  same rate) and smooth over the sensor with a fall-off of about 25% towards the edges. With the lights off the rate
  drops by a factor of 24. The mirror covers block the light well enough for this test, a small remaining leak cannot be
  separated from dark current here.
- **Dark current (not compared with the FLI specification):** about 0.9 ADU/s in the median. If the merged image is
  about 1 e-/ADU (inferred from the step above, not measured), this is about 1 e-/s per pixel at -10 degC.
- **Hot pixels:** about 16600 pixels (0.1% of the sensor) are more than 1000 ADU above the median after 60 s, the same
  number with the lights on and off. A dark frame or a bad pixel map is needed for them. The 300 s frame has pixels at the
  65535 ADU limit.
- **Pattern:** with the lights off the 60 s median of 64 x 64 pixel blocks still varies by a factor of 3 over the sensor
  (38 to 100 ADU with a bias of 17). Amplifier glow or a small leak, not checked.
- **Bias moves between sessions (inferred):** the 2 ms frame gave 17 ADU in mode 0 and 76 ADU in mode 2 with the low
  black level 15605, the module check earlier the same day gave 34 and 107 ADU for the same settings. The merge multiplies
  the low image bias by about 17, so 1 to 2 ADU of drift in the low image gives this. Only two sessions, the cause is not
  known.
- **Not measured:** 300 s with the lights off, 2x2 with the lights off, mode 1 to 3 dark frames. Other temperatures: see
  the next section, the dark frames there are not usable.

## Bias and dark frames versus temperature (2026-12-16)

Through the module over XMPP (pyobs-flipro 2.5.1, pyobs-core 2.42.0), mirror covers closed, gains 16.5 / 2.8, merged
image. The cooler setpoint was changed with `set_cooling` and the frames were taken after the CCD temperature (`DET-TEMP`)
had stayed within 0.3 degC of the setpoint for 3 minutes. Results: `bias_temperature.json` (median, mean, robust sigma,
file name). The mode 0 bias is 2 ms at black level 15680 on both channels, the mode 2 bias is 2 ms at 15800 (high) and
15605 (low), as in the module config. The robust sigma of every bias frame is 5.93 ADU (a median absolute deviation of
4 ADU, the pixel values are integers).

| CCD temperature | Mode 0 bias (median, 2 frames) | Mode 2 bias (median, 2 frames) | Mode 0, 60 s dark (median) |
|---|---|---|---|
| -10 degC (start) | 16, 16 | 76, 76 | 323 |
| 0 degC | 23, 23 | 82, 82 | 310 |
| +10 degC | 29, 29 | 87, 87 | 384 |
| -10 degC (end) | 17, 17 | 76, 76 | 124 |

- **Bias:** rises by about 0.65 ADU/K in mode 0 and about 0.55 ADU/K in mode 2, and returns to the start value when the
  cooler goes back to -10 degC. The two frames at each point are identical in the median. Over 20 K this is 13 ADU in
  mode 0 and 11 ADU in mode 2.
- **Step:** a drift of a few ADU per 10 K does not bring the step back. The mode 2 bias at 15605 stays far below the
  switch (merged about 3154 ADU), and the step appears only if the low black level goes up (15800 on the low channel gave
  a gap of 2966 ADU, see "Merged image: switch and step"). The black level 15605 for the low channel in 2x2 therefore
  does not need a temperature correction in this range, but it is still not a built-in default (other gains and the
  noise above the switch are not measured).
- **Not the cause of the bias drift between sessions:** all frames of the dark test and the module check at -10 degC
  were at the same temperature, and the bias at -10 degC is reproduced here to 1 ADU after a trip to +10 degC. The
  differences of 17 to 31 ADU between sessions (see "Dark frames") are unexplained.
- **The 60 s dark frames cannot be used.** The medians do not follow the temperature (323, 310, 384 and 124 ADU, rates
  above the bias 5.1, 4.8, 5.9 and 1.8 ADU/s), and the last one is still twice the 0.9 ADU/s measured with the room lights
  off. The mirror covers had been closed shortly before the series (after the step check with light), and the
  room lights were not controlled in it. Residual charge from the bright frames or room light
  are possible (inferred, not tested), dark current alone does not explain a flat rate between -10 and 0 degC. The dark
  current versus temperature needs several dark frames per temperature, the lights off and a wait after the last light
  exposure.

## Readout and pixels

`readout.jsonl` (low 25, high 62): 4096x4096 exposure plus readout 0.004 s, download 0.84 s, noise 3.73 ADU (merged).
2048x2048 (2x2 binned mode): 0.55 s, 3.86 ADU. In the 2x2 case the low and high image means differ
from the 1x1 case (102.8 and 53.3 ADU against about 68 and 100), reason unknown.

`pixels.jsonl` (merged, -10 degC, 60 frames): median pixel noise 3.54 ADU (1st to 99th percentile 2.6 to 6.4). Pixels
above 1.25x the median noise: 11.7%, above 1.5x: 3.6%, 2x: 0.46%, 3x: 8e-5, 5x: 3e-7. No candidates for two-level
(telegraph) pixels in the sample. With 60 frames a rarely switching pixel could be missed. 103k pixels sit more than 10
ADU above the median level and 155k more than 10 ADU below (under 1%), 4 above and 47 below by more than 20 ADU. 5338
pixels vary by more than 45 ADU between frames; their positions were not looked at.

Modes 1 to 3 (2026-12-14, merged, -10 degC, 60 frames, low 2.8, high 16.5, black level 15800, lens cap on):

| Mode | Median pixel noise | RMS | Above 5x median | Two-level in sample |
|---|---|---|---|---|
| 1 | 3.56 ADU | 3.79 | 4.8e-7 | 0 |
| 2 | 3.67 ADU | 3.89 | 9.5e-7 | 0 |
| 3 | 3.68 ADU | 3.90 | 9.5e-7 | 0 |

No hot or noisy pixel problem in any mode; the modes differ by at most 0.12 ADU in median noise. The bias level is 115.5
ADU in mode 1 and about 80 ADU in modes 2 and 3 (per-mode default black levels).

## Temperature

`temperature.jsonl` (low 25, high 62, lens capped). Mean dark rate, ADU/s:

![Read noise, dark signal and hot pixel fraction vs. temperature](images/temperature.png)

| Cooler | Exposure | high | merged | low | TEC duty |
|---|---|---|---|---|---|
| +10 degC | 60 s | 1.85 | 1.68 | 0.089 | 31% |
| +10 degC | 300 s | 1.88 | 1.74 | 0.095 | 30% |
| 0 degC | 60 s | 0.41 | 0.38 | 0.024 | 56% |
| 0 degC | 300 s | 0.41 | 0.42 | 0.023 | 59% |
| -10 degC | 60 s | 0.071 | 0.063 | 0.008 | 88% |
| -10 degC | 300 s | 0.098 | 0.108 | 0.007 | 90% |

The 60 s value at -10 degC is limited by the bias noise (median 0.0), use the 300 s value. The hot-pixel fraction at
-10 degC grows from 0.7% (60 s) to 2.4% (300 s), as the script defines it. The +10 degC rates at 60 s and 300 s agree
within 4%, so there is no light leak (a check of 0.1 s against 30 s frames also showed no signal above 1 ADU).
Warm-up afterwards ended at 20 degC with 9 to 12% TEC duty.

Modes 1 to 3 (2026-12-14, one cooling cycle with all modes at each temperature, black level 15800, low 2.8, high 16.5,
lens capped; mode 0 above is at black level 15680). Median dark rate of the high image at 300 s, ADU/s per pixel:

| Mode | -10 degC | 0 degC | 10 degC | Doubling every |
|---|---|---|---|---|
| 0 (rolling, 1x1) | 0.052 | 0.33 | 1.72 | 4.0 degC |
| 1 (global, 1x1) | 0.057 | 0.32 | 1.64 | 4.1 degC |
| 2 (rolling, 2x2) | 0.122 | 0.64 | 3.15 | 4.3 degC |
| 3 (global, 2x2) | 0.140 | 0.65 | 3.17 | 4.4 degC |

- Modes 0 and 1 agree within about 10%, so the shutter type does not change the dark current. With the high gain of
  0.83 e-/ADU this is about 0.045 e-/s/pixel at -10 degC (calculated).
- A 2x2 pixel collects 4x the dark charge, so about 7 ADU/s at 10 degC would be expected, but 3.2 is measured. This fits
  the unexplained 2x2 gain (about 2x e-/ADU). Inferred, the 2x2 gain was not measured directly.
- Bias noise is 4.5 to 4.8 ADU (high) and 3.7 to 3.9 ADU (merged) in all modes and temperatures, 0.1 to 0.2 ADU higher in
  the 2x2 modes and about 0.1 ADU higher at +10 than at -10 degC.
- Hot-pixel fraction (merged, as the script defines it) at -10 degC: 0.6 to 1.1% at 60 s, 2.3 to 6.2% at 300 s. At 10 degC
  and 300 s: 17 to 25% in modes 1 to 3, 13% in mode 0.
- The 60 s rate at -10 degC is limited by the bias subtraction (60 s and 300 s differ by up to 40%), use the 300 s median.
- A first run of this step was cut off by a power outage that reached the camera and is not included.

## Flat fields

`flat.jsonl`, `gain_fit.csv`: photon transfer fit per image and gain setting, from flat pairs, read noise from the
bias frames. High image (low gain fixed at 2.8):

![Noise variance vs. signal and linearity of the flats](images/flat.png)

| High gain | e-/ADU | Read noise (e-) |
|---|---|---|
| 2.4 | 5.43 | 8.7 |
| 4.4 | 2.91 | 5.7 |
| 6.2 | 2.17 | 5.1 |
| 16.5 | 0.82 to 0.83 | 3.70 to 3.76 |

e-/ADU times the gain value is about 13 for all of them. Low image (high gain 16.5 unless noted):

| Low gain | e-/ADU | Full well (ke-) | Read noise (e-) |
|---|---|---|---|
| 2.8 | 17.4 to 18.5 | 71 to 76 | 35 to 49 |
| 4.4 | 11.4 | 47 | 27 |
| 6.2 | 7.9 | 32 | 20 |
| 11.0 | 4.8 | 20 | 16 |
| 16.5 | 3.4 | 14 | 2.6 (unreliable, image clipped) |

e-/ADU times the gain value is about 50. Nonlinearity of the high and low image is within about 1 to 2% over the
used range of the flat series.

Fits that failed or are doubtful:
- **Merged image:** one straight line does not fit it. Its level and variance jump where the camera switches from the
  high to the low image (up to 100% nonlinearity, 5 to 70% slope errors in the older fits). `gain_table` now fits the part
  that follows the high image (`merged_high`) and the part that follows the low image (`merged_low`) separately and leaves
  the exposures near the switch out. A part is kept only with at least 5 points and a slope error below 20%, so most
  settings have no merged fit (15 `merged_high` and 10 `merged_low` rows of 55 settings). The old `merged` rows in
  earlier versions of `gain_fit.csv` are not valid.
- High image at low gain 2.4 (index 21): 1.3 +- 1.5 e-/ADU, at low gain 16.5 (index 62): 1.5 +- 0.36. Both are off
  from the 0.82 e-/ADU of the other settings with high gain 16.5.
- Low image at low index 21 (2.4): 13.1 e-/ADU, which gives 31 for e-/ADU times gain instead of about 50. Not
  reproduced in the -10 degC repeat below (21.35 e-/ADU, 51), so it was a problem of this 18 degC run.
- No fits for the high image at low 25 with high 11.0 and 16.5 (it saturates after a few exposures), and none for low
  index 1 (the low image saturated at 871 ADU).
- The full scale of the high image where it saturates varies between 3436 and 4053 ADU with the setting.
### Mode 0 repeat at -10 degC (2026-12-14)

`flat.jsonl` labels `m0_*_B15800`: mode 0, black level 15800, cooler at -10.0 degC, same method as the 18 degC run
(black level 15680, cooler off). An earlier attempt ran at -2 degC (the setpoint had been left there by my module
tests, not understood) and was removed. e-/ADU, 18 degC against -10 degC:

| Setting (low / high gain) | Image | 18 degC | -10 degC | e-/ADU times gain at -10 degC | Full well at -10 degC (ke-) |
|---|---|---|---|---|---|
| 2.8 / 2.4 | high | 5.43 | 5.47 | 13.1 | 22.4 |
| 2.8 / 4.4 | high | 2.91 | 2.93 | 12.9 | 12.0 |
| 2.8 / 6.2 | high | 2.17 | 2.05 | 12.7 | 8.4 |
| 11.0 / 16.5 | high | 0.82 | 0.82 | 13.5 | 3.3 |
| 6.2 / 16.5 | high | 0.83 | 0.83 | 13.6 | 3.4 |
| 16.5 / 16.5 | high | 1.48 | 0.82 | 13.6 | 3.4 |
| 2.8 / 2.4 to 16.5 | low | 17.4 to 18.5 | 18.3 to 18.7 | 51 to 52 | 75 to 76 |
| 2.4 / 16.5 | low | 13.08 | 21.35 | 51.2 | 87 |
| 4.4 / 16.5 | low | 11.39 | 11.59 | 51.0 | 47.5 |
| 6.2 / 16.5 | low | 7.89 | 8.01 | 49.6 | 32.8 |
| 11.0 / 16.5 | low | 4.77 | 4.78 | 52.6 | 19.6 |
| 16.5 / 16.5 | low | 3.38 | 3.26 | 53.8 | 13.3 |

- **The gain does not depend on temperature** within a few percent (high image 0.82 and 2.9 e-/ADU unchanged). The
  spread of the low image at 2.8 is smaller than in the 18 degC run (18.3 to 18.7 against 17.4 to 18.5).
- Two fits that were off at 18 degC are fine now: low index 21 (13.08 to 21.35 e-/ADU) and the high image at
  low 16.5 (1.48 to 0.82).
- Low index 1 (0.4) still gives an unphysical 215 e-/ADU and 195 ke- full well. The missing fit for the high image at
  low 2.8 / high 16.5 and the missing read noise were fixed afterwards, see the next section.

### Mode 0 flat with a high image ladder, and bias at black 15800 (2026-12-14)

`flat` now adds a second exposure ladder for the high image (12 points from 3% to 85% of its own 12 bit full scale),
because at gain 16.5 it saturates at about 5% of the merged ladder. The flat at low 2.8 / high 16.5 and -10 degC was
repeated with 24 exposures (0.019 to 10.0 s); it replaces the 12 records of that setting. A mode 0 bias at black level
15800 and -10 degC was added for all 12 settings (`bias.jsonl`, 0.0000 clipped).

| Image | e-/ADU | Slope error | Bias noise (ADU) | Read noise (e-) | Full well (ke-) |
|---|---|---|---|---|---|
| high 16.5 | 0.833 | 0.006 | 4.52 | 3.77 | 3.4 |
| low 2.8 | 18.2 | 0.002 | 1.91 | 34.7 (not meaningful, quantisation) | 74.5 |
| merged, high part | 0.999 | 0.010 | 3.75 | 3.75 | |
| merged, low part | 1.135 | 0.019 | | | 74.4 |

- The high image matches the datasheet (3.7 e- typical) and the 0.82 to 0.83 e-/ADU from the other high 16.5 fits.
- Nonlinearity of the high image is within 1% from 0.12 to 0.5 s and 2 to 11% off below 0.1 s (probably the known
  rolling reset timing offset, not checked). The low image is within 1% above 0.35 s.
- Merged image (fitted in two parts, see above): about 1.0 e-/ADU where it follows the high image, with 3.75 e- read
  noise (the high image alone gives 3.77 e-), and 1.14 e-/ADU where it follows the low image, with a full well of
  74.4 ke- (the low image gives 74.5 ke-). The two parts differ by 14%, so the camera's merge does not scale both images
  by exactly the same factor (inferred from the two fits, not checked in the driver). The bias-subtracted level of the
  merged image is negative at short exposures, which shifts the intercept but not the slope.

### Modes 1 to 3 (2026-12-14)

`flat.jsonl`, `gain_fit.csv`: black level 15800, cooler at -10 degC (the mode 0 flats were taken at about 18 degC,
cooler off). 12 exposures per setting, same method.

| Setting (low / high gain) | Image | Mode 1 | Mode 2 | Mode 3 |
|---|---|---|---|---|
| 2.8 / 16.5 | low e-/ADU | 17.8 | 37.9 | 37.2 |
| 2.8 / 11.0 | high e-/ADU | no fit | 3.07 | no fit |
| 2.8 / 6.2 | high e-/ADU | 2.05 | 5.04 | 4.95 |
| 2.8 / 4.4 | high e-/ADU | 2.96 | 7.01 | 6.89 |
| 2.8 / 2.4 | high e-/ADU | 5.50 | 12.97 | 13.21 |
| 4.4 / 16.5 | low e-/ADU | 11.4 | 23.2 | 22.7 |
| 6.2 / 16.5 | low e-/ADU | 8.15 | 17.3 | 16.7 |
| 11.0 / 16.5 | low e-/ADU | 4.89 | 10.8 | 10.3 |
| 16.5 / 16.5 | low e-/ADU | 3.45 | 7.34 | 7.81 |
| any / 16.5 | high e-/ADU | 0.83 to 0.85 | 2.00 to 2.09 | 1.97 to 2.22 |

- **Mode 1 matches mode 0** (high 0.83, low 17.8 to 18.6 at 2.8), so the global reset does not change the gain.
- **Modes 2 and 3 agree within about 5%**, and have 2.0 to 2.5 times the e-/ADU of 1x1 on both images. Consistent
  with summing four pixels in the ADC range (inferred, the datasheet does not say). Full well in the low image at
  2.8 is 150 to 160 ke- per binned pixel (73 to 76 ke- in 1x1), the same per original pixel.
- Read noise from the fits exists only for the default setting: 31 e- (mode 1) and 66 e- (modes 2, 3) in the low
  image. The high image at 16.5 was not fitted in this run, so the 2x2 read noise came from the bias noise (9.5 e-);
  it is now measured, see the next section.
  2x2 therefore has about 2.5 times the read noise per binned pixel, i.e. no signal-to-noise gain for faint
  sources, only the faster readout (0.55 s).
- **Unusable or doubtful:** low gain 0.4 (index 1): e-/ADU 99 (mode 1), 374, 533 (modes 2, 3), full wells up to 809 ke-,
  unphysical (the low image saturates early, only 7 to 10 exposures). The high image at gain 16.5 with low 2.8 has no
  fit in any mode. The script chooses the exposure range from the low image, so the high image saturates after a few
  exposures. In mode 3 at low 2.8, high 16.5 the high image saturates at 740 ADU with negative levels (seen in the
  test run). The merged image fits are invalid as in mode 0 and were not evaluated. The fit at low gain 2.4 (index 21) gives e-/ADU times gain of 49 (mode 1), 106 and 105 (modes 2, 3), in line with the other settings (about 50 in 1x1, about 100 in 2x2). So the doubtful mode 0 value (31) is not reproduced and may come from the 18 degC flats.

### Mode 1 at the default gains with a high image ladder (2026-12-15)

`flat_raw.jsonl`, `flat_plan.jsonl`, `flat.jsonl`, `gain_fit.csv`: black level 15800, cooler at -10 degC, low 2.8 /
high 16.5, 24 exposures (12 for the merged and low images up to 8 s and 12 for the high image). It replaces the earlier
12 exposure run of the same setting. Lamp drift between the two frames of a pair stayed below 2% in the low image.

| Image | Mode 0 | Mode 1 |
|---|---|---|
| high, e-/ADU | 0.833 | 0.831 |
| merged_high, e-/ADU | 0.999 | 1.003 |
| low, e-/ADU | 18.2 | 17.6 |
| high read noise, e- | 3.77 | 3.74 |
| merged_high read noise, e- | 3.75 | 3.76 |
| high full well, e- | 3.41 ke- | 3.40 ke- |
| low full well, e- | 74.5 ke- | 71.9 ke- |

Mode 1 matches mode 0 within 1% for the high and merged images (the low image differs by 3.5%, the mode 0 fit used a
different ladder). The global reset does not change gain or noise in 1x1, and the 2x2 modes differ from 1x1 only in
the conversion gain (next section).

### Modes 2 and 3 at the default gains with a high image ladder (2026-12-15)

`flat_raw.jsonl`, `flat_plan.jsonl`, `flat.jsonl`, `gain_fit.csv`: black level 15800, cooler at -10 degC, low 2.8 /
high 16.5, 24 exposures per mode (12 for the merged and low images up to 4.5 s and 12 for the high image up to 0.3 s).
This replaces the 12 exposure runs of the same settings from 2026-12-14, in which the high image sat at its full scale
for most points. Every exposure pair is now stored in `flat_raw.jsonl` as it is measured.

| Image | Mode 0 (1x1) | Mode 2 (2x2 rolling) | Mode 3 (2x2 global) |
|---|---|---|---|
| high, e-/ADU | 0.833 | 2.03 | 2.05 |
| merged_high, e-/ADU | 0.999 | 2.45 | 2.46 |
| low, e-/ADU | 18.2 | 36.9 | 35.8 |
| high read noise, e- | 3.77 | 9.55 | 9.49 |
| merged_high read noise, e- | 3.75 | 9.53 | 9.46 |
| high read noise, ADU (bias) | 4.5 | 4.7 | 4.6 |
| high full well, e- | 3.4 ke- (fit) | 8.3 ke- | 8.4 ke- |
| low full well, e- | 74.5 ke- | 151 ke- | 146 ke- |

- The two 2x2 modes agree within 1 to 3%, so the shutter type does not change gain or noise.
- The read noise in ADU is the same in 2x2 and 1x1 (4.6 to 4.7 against 4.5 ADU). The 9.5 e- come from the 2.4 times
  higher conversion gain (e-/ADU), not from extra noise in ADU. The low image has 2.0 times, the high and merged image
  2.4 times the 1x1 e-/ADU. Why it is not 4 times (a sum of 4 pixels) is not known.
- The low image read noise from the fit (65 and 63 e-) is about twice the 1x1 value, as the e-/ADU is.
- The lamp jumped briefly in a few exposures (drift between the two frames of a pair up to 10% in mode 3 at 0.085 and
  0.115 s, 4 to 8% in mode 2 at 0.124 and 0.168 s). The drift correction of the pair statistics handles most of it,
  and the two modes agree, but a fit without these points was not made. The linearity curve of mode 3 in `flat.png`
  is distorted by them (the fit of level against exposure time includes the points), the gain and noise use variance
  against signal and are not affected.

## Short exposures (2026-12-15)

`short.jsonl`: low 25, high 62, all four modes, one run per mode with a steady lamp (the reference exposure between
the points stayed within about 1 to 2%, the lamp level differed by about 7% between the runs). The cooler was still
settling at the start: mode 2 was measured at 2.6 degC and re-measured at -10 degC with black level 15800 (the first
run clipped the high image at zero, only the repeat is kept), mode 3 at -4.5 degC, modes 0 and 1 at -10 degC. Black
levels 15680 (mode 0), 15660 (modes 1 and 3), 15800 (mode 2). The old mode 0 run at 17.6 degC with a drifting lamp was
replaced.

![Short exposures: level above bias and rate against exposure time](images/short.png)

Level above bias (top, dashed: line fitted from 1 ms) and the rate between neighbouring exposures divided by the rate
of the last interval (bottom). Images with a level below 1 ADU above the bias are plotted at 0.001.

| Mode | Merged rate 0.2 to 0.5 ms | 2 to 5 ms | 20 to 50 ms | 50 to 100 ms |
|---|---|---|---|---|
| 0 | 3.29 ADU/ms | 4.70 | 5.57 | 5.78 |
| 1 | 3.75 | 4.76 | 5.94 | 5.80 |
| 2 | 5.06 | 7.52 | 8.54 | 8.81 |
| 3 | 4.00 | 7.62 | 9.65 | 9.33 |

Findings:

- No signal for exposures up to about 0.1 ms in modes 0 and 2, first signal at 0.2 to 0.5 ms in the high image. In
  mode 1 (global reset) the level is higher at the shortest exposures: 116 ADU at 20 us, 105 ADU at 100 us (merged),
  before it rises. Mode 0 shows 0.6 ADU of this. Cause not known.
- The signal is not proportional to the exposure time. The rate is 43 to 65% of its final value at
  0.2 to 0.5 ms, 81 to 85% at 2 to 5 ms and within 4% of it at 20 to 50 ms, in all modes. A line fitted from
  1 ms upward crosses the bias 1.0 to 2.3 ms before zero exposure (merged: -1453, -2280, -1220, -970 us in modes 0 to
  3). The low image rises the same way (mode 2, 10 to 20 ms against 50 to 100 ms: 0.50 against 0.61 ADU/ms, mode 0:
  0.26 against 0.34), so it is not the merge or the high image. The lamp was steady, so it is not drift (the old
  run with a drifting lamp showed the same ratio, about 64% at 0.2 to 0.5 ms). Whether this is the real exposure
  differing from the set time or a signal dependent response is not known. A series with the same signal and different
  exposure times (dimmer lamp, longer exposures) would separate them.
- The same light gives 2.27 times the low image rate in mode 2 as in mode 0 (706 against 311 ADU/s) and 1.89 times in
  mode 3 as in mode 1 (629 against 333 ADU/s), not 4 times. That is the 2x2 gain again (see below). The lamp
  differed by about 7% between the runs, so the ratios are rough.
- Mode 3 is noisy at the shortest exposures (the level jumps by 2 to 4 ADU between neighbouring points).

For the use at the telescope: exposures below about 2 ms are not linear in time, 0.2 ms is the practical minimum.

## Open points

- Cause of the nonlinear rise of the signal with exposure time (exposure time or signal dependent), see short exposures.
- Print the per-image levels in `short`. The flat
  exposure range is now chosen for the high image too, but not for the other settings (only the reference was rerun).
- The setpoint of -2 degC after my module tests and the 60 s "timeout" of `close()` in my harness have the same cause:
  `CoolingRampMixin.close()` in pyobs-core warms the camera to the off temperature before closing
  (`cooling_warmup_on_close`, on by default, timeout estimated from `cooling_rate_warm`), and my script cut it off after
  60 s. Read from the pyobs-core code, not reproduced.
- Black level per channel (`blackchan`) was measured in modes 0 and 2 only.
- Why the merged image has a step at the switch, and whether a separate low-channel black level in the module (about 15685
  in mode 0, 15605 in mode 2) removes it without a cost, see "Merged image: switch and step".
- Why the 2x2 modes have 2.0 (low image) to 2.4 times (high and merged image) the e-/ADU of 1x1 and not 4 times. The
  9.5 e- read noise in 2x2 is the same 4.6 to 4.7 ADU as in 1x1 (measured, see above). The low image bias rises and falls
  with low gain in the 2x2 modes (76 to 146 ADU) differently from 1x1, unexplained.
- `get_temperatures()` (cooler) is in degC and equals the setpoint at 10, 0 and -10 degC (`temperature.jsonl`).
  `get_sensor_temperature()` is not degC on this camera (-88, -167, -242 at those setpoints, unit unknown); the module
  wrote it to `DET-TEMP` until this was fixed. Whether the cooler temperature equals the die temperature is not known
  (the dark current doubling every 4.0 to 4.4 degC makes it plausible).
- `FliProCamera` was fixed on 2026-12-14 (wait for the exposure time, one SDK thread, 30 s connect) and ran exposures
  of 0.1, 0.5 and 2.0 s and an abort through `cam.open()` on this camera, in a script with a mocked comm. It has not
  run inside a real pyobs setup, and exposures longer than the 30 s readout timeout and the cooling poll next to an
  exposure were not tried.
- The TEC does not turn off at the "off" setpoint (9 to 12% duty).
- `FLILogs/` is written into the working directory by the SDK and is not in `.gitignore`.
- The camera ambient reading is invalid (-59.9 degC). The script uses 20 degC.
- Script bug fixed on 2026-12-14: `--mode` was ignored in the bias step. Run with explicit
  `--mode N --gain-low 25 --gain-high 62 --black-level B`, because the default reference is the state the camera is in.
