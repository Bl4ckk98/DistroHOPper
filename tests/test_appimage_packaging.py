"""AppImage launch targets must survive the temporary mount disappearing."""

from __future__ import annotations

import os
import sys

from distrohopper.core import frozen
from distrohopper.engine import desktop_entry, runs, schedule
from distrohopper.storage.target import Target


def test_appimage_menu_and_timer_use_the_downloaded_file(tmp_path, monkeypatch):
    image = tmp_path / "My Apps" / "DistroHOPper.AppImage"
    image.parent.mkdir()
    image.touch()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", "/tmp/.mount_distro/usr/bin/distrohopper")
    monkeypatch.setenv("APPIMAGE", str(image))
    monkeypatch.setenv("APPDIR", "/tmp/.mount_distro")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("PATH", "/nonexistent")

    entry = desktop_entry.install().read_text()
    assert f'Exec="{image}" gui' in entry
    command, env = schedule.program_command()
    assert command == f'"{image}"' and env == ""
    assert ".mount_distro" not in entry + command


def test_backup_keeps_the_whole_appimage(make_context, tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    ctx = make_context(home)
    image = tmp_path / "DistroHOPper.AppImage"
    image.write_bytes(b"complete AppImage with its runtime")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", "/tmp/.mount_distro/usr/bin/distrohopper")
    monkeypatch.setenv("APPIMAGE", str(image))
    monkeypatch.setenv("APPDIR", "/tmp/.mount_distro")
    monkeypatch.setattr(runs, "restic_for", lambda _ctx: None)

    runs._save_program(ctx, Target(str(tmp_path)), "distrohopper-pc")
    saved = tmp_path / "distrohopper-pc.program/distrohopper"
    assert saved.read_bytes() == image.read_bytes()
    assert saved.stat().st_mode & 0o100


def test_sources_ignore_an_appimage_environment(tmp_path, monkeypatch):
    image = tmp_path / "editor.AppImage"
    image.touch()
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setattr(sys, "executable", "/usr/bin/python3")
    monkeypatch.setenv("APPIMAGE", str(image))
    assert frozen.executable() == os.path.realpath("/usr/bin/python3")


def test_plain_bundle_uses_its_own_executable(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", "/opt/distrohopper")
    monkeypatch.delenv("APPIMAGE", raising=False)
    assert frozen.executable() == os.path.realpath("/opt/distrohopper")


def test_plain_bundle_ignores_an_inherited_editor_appimage(tmp_path, monkeypatch):
    image = tmp_path / "editor.AppImage"
    image.touch()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", "/opt/distrohopper")
    monkeypatch.setenv("APPIMAGE", str(image))
    monkeypatch.setenv("APPDIR", "/tmp/.mount_editor")
    assert frozen.executable() == os.path.realpath("/opt/distrohopper")
