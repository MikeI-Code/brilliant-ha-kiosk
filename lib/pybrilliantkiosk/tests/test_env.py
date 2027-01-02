import ast
import re
import subprocess
from pathlib import Path

import pytest

from pybrilliantkiosk import EnvFile, InvalidArgument, is_secret
from pybrilliantkiosk.env import (
    _BAD_VALUE_RE,
    MASK,
    format_value,
    render_line,
    validate_setting_key,
)

SETUP_TOOL = Path(__file__).resolve().parents[3] / "kiosk" / "ha-kiosk-setup"

SAMPLE = """# header comment
KIOSK_MODE=native
DAY_LEVEL=15

# secrets
MQTT_PASSWORD=hunter2
HA_TOKEN=
DAY_LEVEL=12
NAME="quoted value"
SINGLE='it is'
  INDENT=1
#COMMENTED=1
garbage line
"""


def test_parse_last_wins_and_unquote():
    values = EnvFile.parse(SAMPLE).values()
    assert values["DAY_LEVEL"] == "12"
    assert values["NAME"] == "quoted value"
    assert values["SINGLE"] == "it is"
    assert values["INDENT"] == "1"
    assert "COMMENTED" not in values
    assert list(values)[:2] == ["KIOSK_MODE", "DAY_LEVEL"]


def test_roundtrip_preserves_everything():
    assert EnvFile.parse(SAMPLE).serialize() == SAMPLE
    assert EnvFile.parse("").serialize() == ""
    assert EnvFile.parse("A=1\r\nB=2\r\n").serialize() == "A=1\nB=2\n"


def test_set_updates_last_occurrence_in_place():
    env = EnvFile.parse(SAMPLE).set("DAY_LEVEL", "9")
    text = env.serialize()
    assert text.count("DAY_LEVEL") == 1  # shadowed earlier assignments are dropped
    assert "DAY_LEVEL=15" not in text
    assert "DAY_LEVEL=12" not in text
    assert text.index('DAY_LEVEL="9"') > text.index("HA_TOKEN=")
    assert env.values()["DAY_LEVEL"] == "9"
    assert text.startswith("# header comment\n")


def test_set_appends_new_key_double_quoted():
    # kiosk.env is sourced by root shell scripts: values are written KEY="value" like
    # ha-kiosk-setup's render_env, never bare.
    env = EnvFile.parse("A=1\n").set("B", "has space")
    assert env.serialize() == 'A=1\nB="has space"\n'
    assert env.values()["B"] == "has space"
    assert EnvFile().set("EMPTY", "").serialize() == 'EMPTY=""\n'
    assert render_line("K", "v") == 'K="v"'
    # The written text parses back to the same value (the quotes are not part of it).
    assert EnvFile.parse(env.serialize()).values()["B"] == "has space"


def test_delete_removes_all_assignments():
    env = EnvFile.parse(SAMPLE).delete("DAY_LEVEL")
    assert "DAY_LEVEL" not in env.values()
    assert "# secrets" in env.serialize()


def test_apply():
    env = EnvFile.parse("A=1\nB=2\n").apply({"A": "x", "C": "3"}, ["B"])
    assert env.serialize() == 'A="x"\nC="3"\n'


def test_masking():
    masked = EnvFile.parse(SAMPLE).masked_values()
    assert masked["MQTT_PASSWORD"] == MASK
    assert masked["HA_TOKEN"] == ""  # empty secrets stay empty
    assert masked["KIOSK_MODE"] == "native"
    assert is_secret("my_secret_thing")
    assert not is_secret("DAY_LEVEL")


@pytest.mark.parametrize("key", ["1BAD", "has space", "A-B", "", "A=B"])
def test_invalid_keys(key):
    with pytest.raises(InvalidArgument):
        EnvFile().set(key, "x")
    with pytest.raises(InvalidArgument):
        EnvFile().delete(key)


@pytest.mark.parametrize(
    "value", ["a\nb", "a\rb", "a\x00b", "it's", 'a"b', "a$b", "a`b", "a\\b", "x" * 1025]
)
def test_invalid_values(value):
    with pytest.raises(InvalidArgument):
        format_value(value)


def test_format_value_accepts_shell_metacharacters_that_quoting_makes_inert():
    assert format_value("has space #and=more") == "has space #and=more"
    assert format_value("a;b|c&d>e<f(g)*?~") == "a;b|c&d>e<f(g)*?~"
    assert format_value("") == ""


@pytest.mark.skipif(not SETUP_TOOL.is_file(), reason="kiosk/ha-kiosk-setup not in this checkout")
def test_value_charset_is_exactly_the_setup_tools_plus_single_quote():
    source = SETUP_TOOL.read_text(encoding="utf-8")
    match = re.search(r"^BAD_VALUE = re\.compile\((.*)\)$", source, re.MULTILINE)
    assert match, "BAD_VALUE not found in ha-kiosk-setup"
    setup_regex = re.compile(ast.literal_eval(match.group(1)))
    assert 'or "\'" in val' in source  # the tool rejects a single quote separately
    for code in range(0x100):
        char = chr(code)
        ours = bool(_BAD_VALUE_RE.search(char))
        theirs = bool(setup_regex.search(char)) or char == "'"
        assert ours == theirs, f"charset differs for {char!r}"


# Values that would execute or expand if written bare and sourced by `sh`.
INERT_VALUES = [
    "a;touch injected",
    "a|touch injected",
    "a&touch injected",
    "a>injected",
    "(touch injected)",
    "two words",
    "a b;c",
    "#not-a-comment",
    "*",
    "~",
    "a=b",
    "http://h:8123/p?x=1&y=2",
    "x" * 1024,
]


@pytest.mark.parametrize("value", INERT_VALUES)
def test_written_file_sourced_by_sh_keeps_metacharacters_inert(tmp_path: Path, value: str):
    text = EnvFile().set("SAFE", "1").set("PAYLOAD", value).serialize()
    env_file = tmp_path / "kiosk.env"
    env_file.write_text(text, encoding="utf-8")
    done = subprocess.run(  # noqa: S603
        ["sh", "-c", '. "$1"; printf %s "$PAYLOAD"; printf "|%s" "$SAFE"', "sh", str(env_file)],  # noqa: S607
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    assert done.stdout == f"{value}|1"
    assert done.stderr == ""
    assert not (tmp_path / "injected").exists()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["kiosk.env"]


def test_bare_lines_would_have_been_exploitable(tmp_path: Path):
    """Documents the bug the quoting fixes: the same payload written bare runs the command."""
    env_file = tmp_path / "bare.env"
    env_file.write_text("PAYLOAD=a;touch injected\n", encoding="utf-8")
    subprocess.run(["sh", "-c", '. "$1"', "sh", str(env_file)], cwd=tmp_path, check=True)  # noqa: S603, S607
    assert (tmp_path / "injected").exists()


@pytest.mark.parametrize(
    "key",
    [
        "HA_URL",
        "GESTURE_2_TAP",
        "GESTURE_3_SWIPE_LEFT",
        "SLIDER_TARGET_2",
        "SLIDER_DEBUG",
        "LIVING_ROOM_PAGE",
    ],
)
def test_known_setting_keys(key):
    assert validate_setting_key(key) == key


@pytest.mark.parametrize(
    "key", ["NOPE", "GESTURE_4_TAP", "bad key", "_PAGE", "2_PAGE", "garden_PAGE", "GARDEN_APP"]
)
def test_unknown_setting_keys(key):
    with pytest.raises(InvalidArgument):
        validate_setting_key(key)


def test_parse_setup_keys_forms():
    from pybrilliantkiosk.env import parse_setup_keys

    triple = 'import re\nKEYS = set("""\nA_B C1\nD\n""".split())\nOTHER = "NOT_KEYS"\n'
    assert parse_setup_keys(triple) == {"A_B", "C1", "D"}
    assert parse_setup_keys('KEYS = {"A", "B"}') == {"A", "B"}
    assert parse_setup_keys('KEYS = frozenset(["A B", "C"])') == {"A", "B", "C"}
    assert parse_setup_keys('KEYS: set[str] = {"A"} | {"B"}') == {"A", "B"}
    assert parse_setup_keys('KEYS = {"A", "lower", "9X", "-"}') == {"A"}


def test_parse_setup_keys_is_none_when_not_found():
    from pybrilliantkiosk.env import parse_setup_keys

    for text in (
        "",
        "def broken(:",
        "KEYS = 5",
        'KEYS = {"lower"}',
        'OTHER = {"A"}',
        'x.KEYS = {"A"}',
        "KEYS: int",
        'for KEYS in ["A"]: pass',
    ):
        assert parse_setup_keys(text) is None


def test_parse_setup_keys_reads_the_real_tool():
    from pathlib import Path

    from pybrilliantkiosk.env import KNOWN_KEYS, parse_setup_keys

    tool = Path(__file__).resolve().parents[3] / "kiosk" / "ha-kiosk-setup"
    keys = parse_setup_keys(tool.read_text(encoding="utf-8"))
    assert keys is not None
    assert keys >= KNOWN_KEYS  # the bundled fallback list is never ahead of the tool in the repo


def test_validate_setting_key_with_allowlist():
    assert validate_setting_key("WEATHER_FX", {"WEATHER_FX"}) == "WEATHER_FX"
    with pytest.raises(InvalidArgument):
        validate_setting_key("HA_ZOOM", {"WEATHER_FX"})
    assert validate_setting_key("GESTURE_2_TAP", set())  # the pattern rule always applies
    with pytest.raises(InvalidArgument):
        validate_setting_key("bad key", {"bad key"})


def test_reconcile_and_drift_keys():
    from pybrilliantkiosk.env import drift_keys, reconcile

    saved = EnvFile.parse('# c\nA="1"\nB="2"\nONLY_SAVED="s"\n')
    running = EnvFile.parse('A="1"\nB="3"\nC="4"\nBAD="$(x)"\n')
    assert drift_keys(saved, running) == ("B", "ONLY_SAVED", "C", "BAD")
    merged, adopted, skipped = reconcile(saved, running)
    assert adopted == ("B", "C")
    assert skipped == ("BAD",)
    assert merged.serialize() == '# c\nA="1"\nB="3"\nONLY_SAVED="s"\nC="4"\n'
    same, none, nothing = reconcile(saved, saved)
    assert (same, none, nothing) == (saved, (), ())
    assert drift_keys(saved, saved) == ()


def test_set_drops_an_earlier_unsafe_duplicate_instead_of_carrying_it_over():
    env = EnvFile.parse('A=1;rm -rf /\nB="2"\nA="ok"\n')
    assert env.unsafe_lines() == ("A",)
    fixed = env.set("A", "new")
    assert fixed.serialize() == 'B="2"\nA="new"\n'
    assert fixed.unsafe_lines() == ()
    assert env.set("C", "3").unsafe_lines() == ("A",)  # untouched keys are not rewritten


def test_unsafe_lines_names_what_a_root_shell_would_run():
    text = "\n".join(
        [
            "# a comment with `backticks` and $(subshell) is inert",
            "",
            "   ",
            'OK_QUOTED="has space; and | pipes & more > redirects"',
            "OK_SINGLE='single quoted'",
            "OK_BARE=http://ha.local:8123/path,x=1@%+-_",
            "OK_EMPTY=",
            "  INDENTED=1",
            "BARE_SEMI=1;rm -rf /",
            "BARE_SPACE=a b",
            'DOLLAR="$(id)"',
            'TICK="`id`"',
            'BACKSLASH="a\\b"',
            "SINGLE_DOLLAR='$HOME'",
            'TRAILING="x" # comment',
            'TRAILING_CMD="x"; id',
            'UNTERMINATED="x',
            "export EXPORTED=1",
            "rm -rf /",
            "lower_case=ok",
            'LONG="' + "x" * 1025 + '"',
        ]
    )
    assert EnvFile.parse(text).unsafe_lines() == (
        "BARE_SEMI",
        "BARE_SPACE",
        "DOLLAR",
        "TICK",
        "BACKSLASH",
        "SINGLE_DOLLAR",
        "TRAILING",
        "TRAILING_CMD",
        "UNTERMINATED",
        "line 18",
        "line 19",
        "LONG",
    )


def test_every_line_this_class_renders_is_safe():
    env = EnvFile().set("A", "x; y | z & (w) > v").set("B", "").set("C", "a b")
    assert env.unsafe_lines() == ()
    assert EnvFile.parse(SAMPLE).unsafe_lines() == ("line 13",)  # "garbage line"


def test_known_keys_equal_the_setup_tools_keys():
    """KNOWN_KEYS is the fallback list: it must never lag the ha-kiosk-setup of this repository."""
    from pathlib import Path

    from pybrilliantkiosk.env import KNOWN_KEYS, parse_setup_keys

    tool = Path(__file__).resolve().parents[3] / "kiosk" / "ha-kiosk-setup"
    if not tool.is_file():
        pytest.skip("kiosk/ha-kiosk-setup is not next to the library (running from an sdist)")
    keys = parse_setup_keys(tool.read_text(encoding="utf-8"))
    assert keys is not None
    assert keys == KNOWN_KEYS
    assert "WEATHER_FX" in KNOWN_KEYS
