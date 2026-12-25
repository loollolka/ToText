"""The starter is C#, but it relies on facts of this folder. They are checked here."""

import re
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
LAUNCHER = {file.name: file.read_text(encoding="utf-8") for file in (PROJECT / "launcher").glob("*.cs")}
CYRILLIC = re.compile("[А-Яа-яЁё]")


def test_build_compiles_every_source_file():
    build = (PROJECT / "build.cmd").read_text(encoding="utf-8")
    assert LAUNCHER
    for name in LAUNCHER:
        assert f"launcher\\{name}" in build


def test_build_reads_the_version():
    lines = [line for line in (PROJECT / "pyproject.toml").read_text(encoding="utf-8").splitlines() if line.startswith("version = ")]
    assert len(lines) == 1 and re.fullmatch(r'version = "\d+\.\d+\.\d+"', lines[0])


def test_no_folder_of_a_pc_is_built_in():
    for name, text in LAUNCHER.items():
        assert not re.findall(r"[A-Z]:\\[^\"\r\n]*", text), name


def test_every_russian_text_has_an_english_one():
    """Outside of Loc.T( there is no Russian in the code, and never in its second argument."""
    pair = re.compile(r'Loc\.T\(\s*((?:"(?:[^"\\]|\\.)*"[\s+]*)+),\s*((?:"(?:[^"\\]|\\.)*"[\s+]*)+)\)')
    for name, text in LAUNCHER.items():
        text = text.replace("T(\"\\u00a0", "Loc.T(\"\\u00a0") if name == "Loc.cs" else text
        for match in pair.finditer(text):
            assert not CYRILLIC.search(match[2]), (name, match[2])
        rest = pair.sub("", text)
        assert not CYRILLIC.search(rest), (name, CYRILLIC.search(rest) and rest[CYRILLIC.search(rest).start() - 40:][:120])


def test_settings_keys_are_the_same_in_both_programs():
    from vtekst import i18n

    assert f'Key = "{i18n.SETTING}"' in LAUNCHER["Loc.cs"]
    assert '"TOTEXT_DATA"' in LAUNCHER["Program.cs"] and '"--explorer-menu"' in LAUNCHER["Program.cs"]
