"""What a release is made of: the files in the bundle, and the checks that run before one."""

from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def bundle(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The folder build-bundle.sh packs: its own copying lines, without the packing (GNU tar)."""
    folder = tmp_path_factory.mktemp("bundle")
    script = (ROOT / "scripts" / "build-bundle.sh").read_text(encoding="utf-8")
    copying = script[script.index("mkdir -p") : script.index('echo "$VERSION" >')]
    subprocess.run(  # noqa: S603
        ["/bin/bash", "-euc", copying],
        check=True,
        env={"PATH": "/usr/bin:/bin", "ROOT": str(ROOT), "B": str(folder), "OUT": str(folder)},
    )
    return folder


def test_every_file_of_ours_that_the_kiosk_loads_is_in_the_bundle(bundle: Path) -> None:
    """A module left out is not missed before a service fails to start on somebody's panel."""
    flat = bundle / "ha-kiosk"
    ours = {p.stem: p.name for d in ("kiosk", "tools") for p in (ROOT / d).glob("*.py")}
    needed: dict[str, str] = {}
    for script in flat.glob("*.py"):
        source = script.read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(source)):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and not node.level:
                names = [node.module or ""]
            needed.update({ours[name]: script.name for name in names if name in ours})
    for text in [*flat.glob("*.py"), *flat.glob("*.sh"), *(bundle / "systemd").iterdir()]:
        source = text.read_text(encoding="utf-8")
        for name in re.findall(r"\b(ha-kiosk-[\w-]+\.(?:py|sh)|kiosk\.qml)\b", source):
            needed[name] = text.name
    assert {"brilliant_bus.py", "strips.py", "ha-kiosk-common.py", "ha-kiosk-display.sh"} <= set(
        needed
    )
    missing = {name: by for name, by in needed.items() if not (flat / name).is_file()}
    assert missing == {}


def test_the_ui_finds_its_own_parts_in_the_bundle(bundle: Path) -> None:
    native = bundle / "ha-kiosk" / "native"
    for qml in native.glob("*.qml"):
        source = re.sub(r"//.*", "", qml.read_text(encoding="utf-8"))
        for name in re.findall(r"[\"']([A-Z]\w*\.(?:qml|js))[\"']", source):
            assert (native / name).is_file(), f"{qml.name}: {name}"


def test_a_change_is_checked_with_the_same_tools_everywhere() -> None:
    """Two versions of ruff format differently: what passes here would then fail there."""
    pins = (ROOT / "requirements_test.txt").read_text(encoding="utf-8")
    for tool in ("ruff", "mypy"):
        wanted = re.findall(rf"^{tool}==([\d.]+)$", pins, re.M)
        assert len(wanted) == 1, tool
        for workflow in ("integration.yml", "publish-lib.yml"):
            text = (ROOT / ".github" / "workflows" / workflow).read_text(encoding="utf-8")
            found = re.findall(rf"\b{tool}(?:==|@)([\d.]+)", text)
            assert found, f"{workflow} names no {tool}"
            assert set(found) == set(wanted), f"{workflow}: {tool}"


def test_the_checks_start_for_every_folder_the_tests_read() -> None:
    text = (ROOT / ".github" / "workflows" / "integration.yml").read_text(encoding="utf-8")
    lists = re.findall(r"^    paths:\n((?:      - .*\n)+)", text, re.M)
    assert len(lists) == 2  # a push and a pull request
    paths = [set(re.findall(r'- "([^"]+)"', block)) for block in lists]
    assert paths[0] == paths[1]
    read: set[str] = set()
    for test in (ROOT / "tests").glob("*.py"):
        read |= set(re.findall(r'ROOT / "([\w-]+)"', test.read_text(encoding="utf-8")))
    folders = {name for name in read if (ROOT / name).is_dir() and not name.startswith(".")}
    assert {"kiosk", "native", "docs", "scripts"} <= folders
    covered = {path.split("/")[0] for path in paths[0]}
    assert folders <= covered
