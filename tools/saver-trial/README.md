# Trial: what do moving screensaver backgrounds cost?

Not part of a release. To be removed, with `tests/test_saver_trial.py`, before a pull request.

- `draw.py <installed native folder> <out>`: draws the cases off screen on a computer with PyQt5 5.15, inside a copy of a panel's installed screen files, and counts drawing commands.
- `run.sh <77|69|87> quick|long|wake|look|log|stop|restore`: measures on a panel. `measure.py` is what runs there.
- `cases.json`: the cases, as the settings of the screensaver.

The panel needs v1.7.8-themes.11-perf.8 or a build with the same parts (Kitchen and Foyer have it, Office does not). Only the screensaver is new in the trial's copy;
all pages are the installed ones.

## What happens on a panel

Only between the end of the night (`SLEEP_END`) and its start. Nothing is installed and no setting is changed. The screen
and display services restart once with changed copies from memory (`/run`), and once more at the end with their own
files. The script then compares checksums of the settings, version, and screen files, and that `message_bus` was not
restarted. A restart of the panel ends the trial as well.

During the trial the panel can be used. The screensaver returns 30 s after the last touch, movement does not end it, and
a case that was interrupted starts again.

| Part | What it measures | Time |
|---|---|---|
| `quick` | each of 18 cases: processor use of the screen program (with its threads) and of the whole panel, clock speed, pictures a second | about 26 minutes |
| `long` | photos, stars with trails and shadow, and waves with shadow, 15 minutes each: temperature (mean of the last 3 minutes), memory, processor use | about 50 minutes |
| `wake` | the same three, 8 wakes each: from the request until the state is "awake", and until the next two pictures | about 21 minutes |
| `look` | for the eyes only: speeds, trails, the gradient's looks, the shadow, rain, and snow, 2 minutes each, twice | about 58 minutes |

Both panels can run at the same time.

## What counts as acceptable

On the 1st generation, against the photos measured in the same visit:
- the screen program under 15 % of one core at 15 pictures a second, without the shadow. The user chose 30 as the default of rain and snow after seeing it on both panels, which costs about twice that,
- at most 3 degrees warmer after 15 minutes,
- the median wake at most 0.05 s later,
- memory within 5 MB, and no picture rate below the one asked for.

If the 1st generation misses it: a lower rate, then moving for some minutes and standing still after that (standing still
costs nothing), then only on the 2nd generation.

Only a look at both panels tells whether the gradient shows steps or grain, whether it moves smoothly, and how the trails and the shadow look: `look`.
