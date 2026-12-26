"""The display service's own defaults, for a settings file that says nothing (an older install).

Its settings lines run in a real shell with an empty environment.
"""

from __future__ import annotations

import re
import subprocess

from tests.test_kiosk_ha_settings import TABLE
from tests.test_kiosk_settings_keys import ROOT, _script_keys


def _display_defaults() -> dict[str, str]:
    """Every setting of ha-kiosk-display.sh as it is when the settings files say nothing."""
    text = (ROOT / "kiosk" / "ha-kiosk-display.sh").read_text(encoding="utf-8")
    lines = text[text.index("\nSLEEP_START=") : text.index("\nexport TZ=")]
    names = sorted(k for k in _script_keys() if re.search(rf"^{k}=\$", lines, re.M))
    done = subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", lines + "".join(f'\necho "{name}=${name}"' for name in names)],
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=True,
    )
    return dict(line.split("=", 1) for line in done.stdout.splitlines())


def test_the_display_service_has_the_defaults_that_are_documented_and_shown() -> None:
    """An older kiosk.env lacks the newer keys. The panel then runs on the script's own defaults,
    while Home Assistant shows those of ha-kiosk-mqtt.py and the example file promises a third set."""
    script = _display_defaults()
    assert len(script) > 20
    example = (ROOT / "config" / "kiosk.env.example").read_text(encoding="utf-8")
    documented = dict(re.findall(r"^#?([A-Z][A-Z0-9_]+)=([^ #\n]*)", example, re.M))
    assert {k: v for k, v in script.items() if k in documented and documented[k] != v} == {}
    shown = {s.var: {"ON": "1", "OFF": "0"}.get(s.default, s.default) for s in TABLE if not s.alias}
    assert {k: v for k, v in script.items() if k in shown and shown[k] != v} == {}
    assert {"MOTION_WAKE", "IDLE_DIM_SECS", "DIM_LEVEL", "SMART_DIM"} <= set(script) & set(shown)
