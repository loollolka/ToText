"""The Explorer entry, with a made-up registry: the real one is never touched here."""

import pytest

from vtekst import i18n, shellmenu


class FakeRegistry:
    HKEY_CURRENT_USER = "HKCU"
    REG_SZ = 1

    def __init__(self):
        self.keys = {}
        self.writes = 0

    class Key:
        def __init__(self, path):
            self.path = path

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    def CreateKey(self, _root, path):
        self.writes += 1
        self.keys.setdefault(path, {})
        return self.Key(path)

    CreateKeyEx = CreateKey

    def OpenKey(self, _root, path, *_):
        if path not in self.keys:
            raise FileNotFoundError(path)
        return self.Key(path)

    def SetValueEx(self, key, name, _reserved, _kind, value):
        self.writes += 1
        self.keys[key.path][name] = value

    def QueryValueEx(self, key, name):
        if name not in self.keys[key.path]:
            raise FileNotFoundError(name)
        return self.keys[key.path][name], self.REG_SZ

    def QueryInfoKey(self, key):
        inside = [path for path in self.keys if path.startswith(key.path + "\\")]
        return len(inside), len(self.keys[key.path]), 0

    def DeleteKey(self, _root, path):
        if path not in self.keys:
            raise FileNotFoundError(path)
        self.writes += 1
        del self.keys[path]


@pytest.fixture
def registry(monkeypatch):
    fake = FakeRegistry()
    monkeypatch.setattr(shellmenu, "winreg", fake)
    return fake


def titles(registry):
    return {values[None] for path, values in registry.keys.items() if path.endswith(shellmenu.VERB)}


def test_a_start_of_the_program_writes_nothing(registry):
    shellmenu.refresh()
    assert registry.writes == 0 and not shellmenu.installed()


def test_switched_on_translated_and_switched_off(registry):
    i18n.set_language("en")
    shellmenu.install()
    assert shellmenu.installed() and titles(registry) == {"Convert to txt"}
    i18n.set_language("ru")
    shellmenu.refresh()
    assert titles(registry) == {"Конвертировать в txt"}
    shellmenu.uninstall()
    assert not shellmenu.installed() and not titles(registry)


def test_keys_of_other_programs_stay(registry):
    shell = shellmenu._BASE + "\\.mp3\\shell"
    registry.keys[shell] = {None: "SomePlayer"}
    registry.keys[shell + "\\SomePlayer"] = {None: "Play"}
    shellmenu.install()
    shellmenu.uninstall()
    assert registry.keys == {shell: {None: "SomePlayer"}, shell + "\\SomePlayer": {None: "Play"}}


def test_unchanged_entry_is_not_written_again(registry):
    shellmenu.install()
    before = registry.writes
    shellmenu.refresh()
    assert registry.writes == before


def test_entry_is_repaired_after_the_folder_was_moved(registry, monkeypatch):
    shellmenu.install()
    monkeypatch.setattr(shellmenu, "_command", lambda: '"X:\\new place\\ToText.exe" "%1"')
    shellmenu.refresh()
    commands = {v[None] for path, v in registry.keys.items() if path.endswith("command")}
    assert commands == {'"X:\\new place\\ToText.exe" "%1"'}


def test_command_uses_the_launcher_if_it_is_there(monkeypatch, tmp_path):
    exe = tmp_path / "ToText.exe"
    monkeypatch.setattr(shellmenu, "launcher_exe", lambda: exe)
    assert "run.pyw" in shellmenu._command()
    exe.write_bytes(b"")
    assert shellmenu._command() == f'"{exe}" "%1"'
