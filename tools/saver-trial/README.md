# Trial: what do moving screensaver backgrounds cost?

Not part of a release. To be removed, with `tests/test_saver_trial.py`, before a pull request.

- `draw.py`: draws the cases off screen on a computer with PyQt5 5.15, and counts drawing commands.
- `run.sh <77|69|87> quick|long|wake|look|log|stop|restore`: measures on a panel. `measure.py` is what runs there.
- `cases.json`: the cases. Rate, number of stars, and speed are in `set`.
- `StarsImages.qml`, `StarsParticles.qml`: the two other ways to draw the stars, for comparison only.

## What happens on a panel

Only between the end of the night (`SLEEP_END`) and its start. Nothing is installed and no setting is changed. The screen
and display services restart once with changed copies from memory (`/run`), and once more at the end with their own
files. The script then compares checksums of the settings, version, and screen files, and that `message_bus` was not
restarted. A restart of the panel ends the trial as well.

During the trial the panel can be used. The screensaver returns 30 s after the last touch, movement does not end it, and
a case that was interrupted starts again.

| Part | What it measures | Time |
|---|---|---|
| `quick` | each of 12 cases: processor use of the screen program (with its threads) and of the whole panel, clock speed, pictures a second | about 17 minutes |
| `long` | photos, stars, and gradient, 15 minutes each: temperature (mean of the last 3 minutes), memory, processor use | about 50 minutes |
| `wake` | photos, stars, and gradient, 8 wakes each: from the request until the state is "awake", and until the next two pictures | about 21 minutes |
| `look` | for the eyes only: stars with trails and the three looks of the gradient, 5 minutes each, twice | about 42 minutes |

Without `SaverDrift.qml` the gradient's cases are left out, and the parts take about 9, 33, and 14 minutes. To add another
background later, add its file and its cases in `cases.json`; nothing in `measure.py` changes.

Set the `long` cases from the results of `quick`, and the gradient's look to the one the user picked, first. Both panels can run at the same time.

## What counts as acceptable

On the 1st generation, against the photos measured in the same visit:
- the screen program under 15 % of one core with the stars, and under 5 % with the gradient,
- at most 3 degrees warmer after 15 minutes,
- the median wake at most 0.05 s later,
- memory within 5 MB, and no picture rate below the one asked for.

If the 1st generation misses it: a lower rate, then moving for some minutes and standing still after that (standing still
costs nothing), then only on the 2nd generation.

Only a look at both panels tells whether the gradient shows steps or grain, and whether it moves smoothly at 15 pictures a
second. The 15 minutes of `long` with the gradient are the time for it.

## A moving background's file

An `Item` that fills its parent, with `property bool running` and, if it has one, `property int rate` (pictures a second).
It exists only while the screensaver shows. `run.sh` takes `SaverDrift.qml` from the `saver-gradient` worktree, or from `DRIFT=`.
