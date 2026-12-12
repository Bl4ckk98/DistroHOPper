"""The DistroHOPper name: menu entry, logo, and what still works under the former name."""

from __future__ import annotations

import json
import os
from pathlib import Path

from distrohopper import APP_ID, APP_NAME, LEGACY_ID
from distrohopper.core.paths import AppPaths
from distrohopper.engine import desktop_entry
from distrohopper.modules.shell import strip_block
from distrohopper.storage import scan_folder


def test_names():
    assert (APP_ID, APP_NAME) == ("distrohopper", "DistroHOPper")


def test_settings_of_the_former_name_move_once(tmp_path):
    old_state = tmp_path / ".local/state" / LEGACY_ID
    (old_state / "runs").mkdir(parents=True)
    (old_state / "logs").mkdir()
    (old_state / "logs/r1.log").write_text("log")
    (old_state / "runs/r1.json").write_text(json.dumps({"id": "r1", "log": str(old_state / "logs/r1.log")}))
    old_config = tmp_path / ".config" / LEGACY_ID / "jobs"
    old_config.mkdir(parents=True)
    (old_config / "disk.toml").write_text('id = "disk"\n')
    paths = AppPaths.from_env({}, home=tmp_path).ensure()
    assert (paths.config / "jobs/disk.toml").is_file()
    record = json.loads((paths.runs / "r1.json").read_text())
    assert record["log"] == str(paths.logs / "r1.log") and Path(record["log"]).read_text() == "log"
    assert not (tmp_path / ".config" / LEGACY_ID).exists()


def test_copies_with_the_former_name_are_found(tmp_path):
    copy = tmp_path / f"{LEGACY_ID}-oldpc"
    copy.mkdir()
    (copy / "manifest.json").write_text(json.dumps({"format": 3, "source": {"host": "oldpc"}, "updated": 1}))
    new = tmp_path / "distrohopper-newpc"
    new.mkdir()
    (new / "manifest.json").write_text(json.dumps({"format": 3, "source": {"host": "newpc"}, "updated": 2}))
    assert {c.host for c in scan_folder(tmp_path)} == {"oldpc", "newpc"}


def test_shell_blocks_of_the_former_name_are_replaced():
    lines = ["# mine", "# >>> Migrazione Linux >>>", "alias a=b", "# <<< Migrazione Linux <<<", "export X=1"]
    assert strip_block(lines) == ["# mine", "export X=1"]


def test_menu_entry_and_icon(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("PATH", "/nonexistent")
    entry = desktop_entry.install()
    text = entry.read_text()
    assert entry == tmp_path / "applications/distrohopper.desktop"
    assert "Name=DistroHOPper" in text and "Icon=distrohopper" in text and " -m distrohopper gui" in text
    icon = tmp_path / "icons/hicolor/scalable/apps/distrohopper.svg"
    assert icon.read_text().startswith("<svg") and desktop_entry.installed()
    desktop_entry.uninstall()
    assert not entry.exists() and not icon.exists()


def test_exec_quoting():
    assert desktop_entry._quote("/opt/DistroHOPper/distrohopper") == "/opt/DistroHOPper/distrohopper"
    assert desktop_entry._quote("/home/me/My Apps/distrohopper") == '"/home/me/My Apps/distrohopper"'
    assert desktop_entry._quote('/tmp/a"$b') == '"/tmp/a\\"\\$b"'


def test_logo_is_shipped_and_valid():
    from importlib import resources

    svg = (resources.files("distrohopper.data") / "distrohopper.svg").read_text()
    assert svg.startswith("<svg") and 'viewBox="0 0 64 64"' in svg
    root = Path(__file__).resolve().parents[1]
    for name in ("distrohopper-wordmark.svg", "distrohopper-wordmark-dark.svg"):
        assert (root / "docs/assets" / name).read_text().count("<path") >= 2
    assert os.access(root / "tools/build-portable.sh", os.X_OK)
