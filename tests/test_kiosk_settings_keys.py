"""Every setting the kiosk reads must be on ha-kiosk-setup's allowlist (KEYS).

WEATHER_FX shipped in the nightly without being added, so the setup tool (and anything that
validates against it) rejected a setting the UI uses.
"""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _setup_keys() -> set[str]:
    src = (ROOT / "kiosk" / "ha-kiosk-setup").read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "KEYS" for t in node.targets
        ):
            segment = ast.get_source_segment(src, node.value) or ""
            return set(re.findall(r"[A-Z][A-Z0-9_]+", segment))
    raise AssertionError("KEYS not found in kiosk/ha-kiosk-setup")


def _documented_keys() -> set[str]:
    text = (ROOT / "config" / "kiosk.env.example").read_text(encoding="utf-8")
    return set(re.findall(r"^([A-Z][A-Z0-9_]+)=", text, re.M))


def _qml_file_keys() -> set[str]:
    """Keys the QML UI looks up in what Ha.parseEnv / Ha.settings made of the settings files."""
    keys: set[str] = set()
    for qml in (ROOT / "native").glob("*.qml"):
        code = re.sub(r"//.*", "", qml.read_text(encoding="utf-8"))
        # conf.TEXT_SCALE, Ha.parseEnv(...).WEATHER_FX, Ha.setting("CAPTURE_LIVE_VIEW", ...),
        # env("DOORBELL", ...)
        keys |= set(re.findall(r"(?:\bconf|\))\.([A-Z][A-Z0-9_]+)\b", code))
        keys |= set(re.findall(r"\b(?:setting|env)\(\"([A-Z][A-Z0-9_]+)\"", code))
    return keys


def _allowed(key: str, keys: set[str]) -> bool:
    """KEYS, or one of ha-kiosk-setup's KEY_PATTERNS (gesture bindings)."""
    return (
        key in keys
        or re.fullmatch(r"GESTURE_[23]_(TAP|SWIPE_(LEFT|RIGHT|UP|DOWN))", key) is not None
        or re.fullmatch(r"SLIDER_(TARGET|GANG|FEED)_[1-9]", key) is not None
    )


def test_documented_settings_are_allowed() -> None:
    keys = _setup_keys()
    assert {k for k in _documented_keys() if not _allowed(k, keys)} == set()


def test_the_list_in_the_integration_guide_is_the_one_of_the_tool() -> None:
    text = (ROOT / "docs" / "INTEGRATION.md").read_text(encoding="utf-8")
    block = re.search(r"```\n(KIOSK_MODE HA_URL .*?)```", text, re.S)
    assert block
    assert set(block[1].split()) == _setup_keys()


def test_the_manual_names_every_setting() -> None:
    text = (ROOT / "docs" / "MANUAL.md").read_text(encoding="utf-8")
    named = set(re.findall(r"\b[A-Z][A-Z0-9_]+\b", text))
    for_debugging = {"SLIDER_DEBUG", "SLIDER_SLOTS"}
    assert _setup_keys() - named - for_debugging == set()


def test_settings_read_by_the_ui_are_allowed() -> None:
    found = _qml_file_keys()
    # the scan itself works: one key of each way of looking a setting up
    assert {"WEATHER_FX", "TEXT_SCALE", "CAPTURE_LIVE_VIEW", "DOORBELL", "HA_URL"} <= found
    assert found - _setup_keys() == set()


# Read from the environment by a service, but not a setting of kiosk.env: where the tests put their
# own gst-inspect.
INTERNAL = {"GST_INSPECT"}


def _script_keys() -> set[str]:
    """What the services and scripts look up: env.get("X"), ENV["X"], _env_int(env, "X"), ${X:-1}."""
    keys: set[str] = set()
    for path in sorted((ROOT / "kiosk").iterdir()):
        if path.suffix == ".py":
            code = path.read_text(encoding="utf-8")
            keys |= set(
                re.findall(r"\b(?:env|ENV|cfg|settings|e)\.get\(\"([A-Z][A-Z0-9_]+)\"", code)
            )
            keys |= set(re.findall(r"\bENV\[\"([A-Z][A-Z0-9_]+)\"\]", code))
            keys |= set(
                re.findall(r"\b(?:_env_int|_zero_or|flag)\((?:env, )?\"([A-Z][A-Z0-9_]+)\"", code)
            )
        elif path.suffix == ".sh":
            code = path.read_text(encoding="utf-8")
            keys |= {
                k
                for k, own in re.findall(r"^([A-Z][A-Z0-9_]+)=\$\{([A-Z0-9_]+):-", code, re.M)
                if k == own
            }
            keys |= {
                k
                for k, own in re.findall(
                    r'^([A-Z][A-Z0-9_]+)=\$\(whole "\$([A-Z0-9_]+)"', code, re.M
                )
                if k == own
            }
    return keys


def test_settings_read_by_the_services_are_allowed() -> None:
    keys, found = _setup_keys(), _script_keys()
    assert {
        "IDLE_DIM_SECS",
        "MOTION_STAY_SCORE",
        "CAPTURE_LIVE_FPS",
        "ALLOW_MIC",
        "SWAP_MB",
    } <= found
    assert {k for k in found if not _allowed(k, keys)} == INTERNAL
