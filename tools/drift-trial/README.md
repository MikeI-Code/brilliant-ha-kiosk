# Trial: a gradient that slowly moves

Not part of a release. To be removed before a pull request.

`draw.py` draws `native/SaverDrift.qml` off screen on a computer with PyQt5 5.15: `cost` counts the drawing commands of
each look, `look` checks the size of the steps over the whole movement with six gradients,
`saver` runs the screensaver with its settings, `shade` counts the commands with each `SCREENSAVER_SHADE`, and
`clip` makes the pictures for a clip.
`live.html` draws the looks live in a browser at the three rates, to compare them by eye.
On a panel it is measured with the trial of the `saver-starfield` branch.
