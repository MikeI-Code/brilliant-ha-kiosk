"""The UI's one reader of kiosk.env / overrides.env (``Ha.parseEnv`` in native/Ha.qml) reads a
settings file exactly like ``parse_env`` in kiosk/ha-kiosk-common.py, which the services use.

There is no QML engine here, but the function is plain JavaScript: where ``node`` is installed
its text is taken out of Ha.qml and run on the same sample files as the Python readers, and on
every character that could be a blank or a forbidden one. Without ``node`` only the text is
pinned (the last tests of this file, which always run).
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import re
import shutil
import subprocess
import types
from pathlib import Path

import pytest

from tests.test_kiosk_env_readers import ALL_TEXTS

ROOT = Path(__file__).resolve().parent.parent
NATIVE = ROOT / "native"
HA_QML = (NATIVE / "Ha.qml").read_text(encoding="utf-8")
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

KIOSK_ENV = "/etc/ha-kiosk/kiosk.env"
OVERRIDES_ENV = "/var/lib/ha-kiosk/overrides.env"

MORE_TEXTS = [
    "A=1\nA=2\nA='bad\nB = 1\nC= 1\nD =1\n",
    "A=\nB=\"\"\nC=''\nD=\"\nE='\nF=\"'\n",
    "A='x'  # c\nB=\"x\" # c\nC=x # c\nD=x#c\n",
    'A=\'a b\'\nB="a\'b"\nC=\'a"b\'\nD=""x""\n',
    "export A=1\n export B=2\nexportC=3\nEXPORT=4\n",
    "A1_=1\n1A=1\n_A=1\na=1\nA-B=1\nA.B=1\nA=B=C\n=\nA\n",
    "A=1\r\nB=a\rb\r\nC=3\r",
    "A=a\u2028B=2\nC=a\u2029D=4\nE=a\x85F=6\nG=7\n",
    "A=\u00e9\u00e8 \u4e2d\u6587 \U0001f600\nB=\x7f\nC=\x9f\nD=\xa0x\xa0\n",
    "A=" + "\U0001f600" * 1024 + "\nB=" + "\U0001f600" * 1025 + "\nC='" + "z" * 1024 + "'\n",
    "A=1",
    "\n#\n# A=1\n   #A=1\nA=#1\n",
    "__proto__=1\nCONSTRUCTOR=1\nTO_STRING=2\n",
]


def _characters() -> list[str]:
    """One file per character and place: around a line, around a value and inside one. Every
    character up to U+30FF (all the blanks and control characters there are) and U+FEFF."""
    texts = []
    for code in [*range(0x3100), 0xFEFF]:
        if 0xD800 <= code <= 0xDFFF:
            continue
        c = chr(code)
        texts += [f"{c}K=1{c}\nZ=9", f"K={c}v{c}\nZ=9", f"K=a{c}b\nZ=9"]
    return texts


def _function(name: str) -> str:
    """The text of one function of Ha.qml (a member of the singleton, four spaces in)."""
    found = re.search(rf"^    function {name}\(.*?^    }}$", HA_QML, re.M | re.S)
    assert found, f"function {name} not found in Ha.qml"
    return found.group()


@pytest.fixture(scope="module")
def common() -> types.ModuleType:
    loader = importlib.machinery.SourceFileLoader(
        "ha_kiosk_common_qml_env", str(ROOT / "kiosk" / "ha-kiosk-common.py")
    )
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def _node(script: str, data: object) -> object:
    assert NODE
    done = subprocess.run(  # noqa: S603
        [NODE, "-e", script],
        input=json.dumps(data),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=True,
    )
    return json.loads(done.stdout)


READ_STDIN = 'var input = JSON.parse(require("fs").readFileSync(0, "utf8"));\n'


@needs_node
def test_the_ui_reads_a_settings_file_exactly_like_the_services(common: types.ModuleType) -> None:
    """One run of node for all of it: the sample files of the Python readers, a few more, and
    every character at every place."""
    texts = [*ALL_TEXTS, *MORE_TEXTS, *_characters()]
    script = (
        _function("parseEnv")
        + "\n"
        + READ_STDIN
        # own keys only, in the order they were set, as pairs: an object would hide "__proto__"
        + "console.log(JSON.stringify(input.map(function (t) { var o = parseEnv(t);"
        + " return Object.keys(o).map(function (k) { return [k, o[k]]; }); })));"
    )
    got = _node(script, texts)
    assert isinstance(got, list) and len(got) == len(texts)
    wrong = [
        (text, pairs, common.parse_env(text)[0])
        for text, pairs in zip(texts, got, strict=True)
        if [list(kv) for kv in common.parse_env(text)[0].items()] != pairs
    ]
    assert wrong[:5] == []


@needs_node
@pytest.mark.parametrize(
    ("kiosk_env", "overrides"),
    [
        ("TEXT_SCALE=1.2\nTAB_LABELS=on\n", ""),
        ("TEXT_SCALE=1.2\nTAB_LABELS=on\n", 'TEXT_SCALE="1.4"\n'),
        ('PHOTO_SECS="30"\n', 'PHOTO_SECS=""\nNIGHT_TINT="1"\n'),
        ("", 'CAPTURE_LIVE_VIEW="1"\n'),
        ("CAPTURE_LIVE_VIEW=1\n", "CAPTURE_LIVE_VIEW=$(x)\n"),  # a rejected line overrides nothing
        ("", ""),
    ],
)
def test_overrides_env_wins_over_kiosk_env_key_by_key(
    common: types.ModuleType, kiosk_env: str, overrides: str
) -> None:
    """Ha.settings() and Ha.setting(), with the two files handed to them here, against
    read_settings of ha-kiosk-common.py (kiosk.env, then overrides.env on top)."""
    script = (
        READ_STDIN
        + "function readFile(path) { return input[path] === undefined ? '' : input[path]; }\n"
        + "\n".join(_function(name) for name in ("parseEnv", "settings", "setting"))
        + "\nconsole.log(JSON.stringify([settings(), setting('TEXT_SCALE', 'unset'),"
        + " setting('PHOTO_SECS', 'unset'), setting('NO_SUCH_KEY', 'unset')]));"
    )
    expected = {**common.parse_env(kiosk_env)[0], **common.parse_env(overrides)[0]}
    assert _node(script, {KIOSK_ENV: kiosk_env, OVERRIDES_ENV: overrides}) == [
        expected,
        expected.get("TEXT_SCALE", "unset"),
        expected.get("PHOTO_SECS", "unset"),
        "unset",
    ]
    assert (common.KIOSK_ENV, common.OVERRIDES_ENV) == (KIOSK_ENV, OVERRIDES_ENV)


# ---------------------------------------------------------------- the text (always run)


def test_the_reader_is_written_with_the_rules_of_parse_env(common: types.ModuleType) -> None:
    body = _function("parseEnv")
    blank = r"[\t\n\v\f\r\x1c-\x1f \x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+"
    assert f"var blanks = /^{blank}|{blank}$/g;" in body
    # every character Python's str.strip() takes for a blank, and no other
    blanks = {chr(c) for c in range(0x110000) if chr(c).isspace()}
    assert {chr(c) for c in range(0x110000) if re.fullmatch(blank, chr(c))} == blanks
    bad = r"""["'`$\\\x00-\x1f\x7f-\x9f\u2028\u2029\ufffd]"""
    # the two quotes and the backtick by their numbers, for whatever reads the QML file
    written = bad.replace('"', r"\x22").replace("'", r"\x27").replace("`", r"\x60")
    assert f"var bad = /{written}/;" in body
    assert common.BAD_VALUE.pattern.replace('\\"', '"') == bad  # Python escapes the quote
    assert 'String(text).split("\\n")' in body  # a line ends at a newline and nowhere else
    assert "/^([A-Z][A-Z0-9_]*)=([\\s\\S]*)$/.exec(line)" in body
    assert 'if (line === "" || line.charAt(0) === "#") continue;' in body
    assert f".length > {common.MAX_VALUE_LEN}) continue;" in body
    assert ".trim()" not in re.sub(r"//.*", "", body)  # String.trim() is not str.strip()
    assert body.count("{") == body.count("}") and body.count("(") == body.count(")")


def test_the_two_files_are_named_once_for_the_overlay() -> None:
    settings = _function("settings")
    assert (
        f'var out = parseEnv(readFile("{KIOSK_ENV}")), over = parseEnv(readFile("{OVERRIDES_ENV}"));'
        in settings
    )
    assert "for (var k in over) out[k] = over[k];" in settings
    # read afresh at every call: nothing of a settings file is kept in a property
    assert not re.search(r"property\s+var\s+_?(settings|env|conf)\b", HA_QML)


def test_no_qml_file_reads_a_settings_file_with_a_pattern_of_its_own() -> None:
    """Every reader goes through Ha.parseEnv / Ha.settings / Ha.setting. overrides.env is named
    in Ha.qml alone; kiosk.env elsewhere only handed straight to Ha.parseEnv, by the readers of
    settings that stay with the settings file."""
    for qml in sorted([*NATIVE.glob("*.qml"), *NATIVE.glob("*.mjs")]):
        code = re.sub(r"//.*", "", qml.read_text(encoding="utf-8"))
        assert not re.search(r"[\x00-\x08\x0b-\x1f\x7f]", code), qml.name  # e.g. a raw backspace
        assert not re.search(r"\\s\*=|=\\s\*", code), qml.name  # KEY\s*=\s*value
        assert not re.search(r"/\^\\?s?\*?[A-Z][A-Z0-9_]+=", code), qml.name  # /^KEY=
        if qml.name == "Ha.qml":
            continue
        assert "overrides.env" not in code, qml.name
        assert "function parseEnv" not in code, qml.name
        named = code.count("kiosk.env")
        own = code.count(f'Ha.parseEnv(Ha.readFile("{KIOSK_ENV}"))')
        # main.qml also names the file in a message on the screen
        assert named == own + (1 if qml.name == "main.qml" else 0), qml.name


def test_what_home_assistant_may_change_is_not_read_from_kiosk_env_alone() -> None:
    """A setting an entity writes goes to overrides.env: read from kiosk.env alone, the switch in
    Home Assistant would say one thing and the screen do another."""
    from tests.test_kiosk_ha_settings import TABLE

    changeable = {setting.var for setting in TABLE}
    seen: set[str] = set()
    for qml in sorted(NATIVE.glob("*.qml")):
        code = re.sub(r"//.*", "", qml.read_text(encoding="utf-8").replace("://", ""))
        only = f'Ha.parseEnv(Ha.readFile("{KIOSK_ENV}"))'
        keys = set(re.findall(re.escape(only) + r"\.([A-Z][A-Z0-9_]*)", code))
        if f"var conf = {only}" in code:
            assert "Ha.settings()" not in code, qml.name  # one meaning of "conf" in a file
            keys |= set(re.findall(r"\bconf\.([A-Z][A-Z0-9_]*)", code))
        assert not keys & changeable, qml.name
        seen |= keys
    assert {"SECURITY_TAB", "LAYOUT_DASHBOARD", "WEATHER_FX", "LOAD_ENTITIES"} <= seen


@needs_node
def test_the_security_tab_can_be_switched_off() -> None:
    main = re.sub(r"//.*", "", (NATIVE / "main.qml").read_text(encoding="utf-8").replace("://", ""))
    allowed = re.search(r"readonly property bool securityAllowed: (.*)$", main, re.M)
    assert allowed
    wanted = {
        "0": False,
        "off": False,
        "FALSE": False,
        "no": False,
        "1": True,
        "on": True,
        "": True,
    }
    script = (
        f"{_function('parseEnv')}\n{READ_STDIN}"
        "var asked, text, Ha = { parseEnv: parseEnv,\n"
        "    readFile: function (path) { asked = path; return text; } };\n"
        "console.log(JSON.stringify(input.map(function (value) {\n"
        f"    text = 'SECURITY_TAB=' + value + '\\n'; return [{allowed.group(1)}, asked]; }})));"
    )
    assert _node(script, list(wanted)) == [[tab, KIOSK_ENV] for tab in wanted.values()]
    # and the one place that opens the tab asks for it
    opened = re.findall(r"^.*securityEnabled = .*$", main, re.M)
    assert len(opened) == 1
    assert (
        "if (Panel.hasSecurity && win.securityAllowed && win.securityTabWanted) win.securityEnabled = true;"
        in opened[0]
    )
    assert "property bool securityEnabled: false" in main
