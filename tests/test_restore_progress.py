"""What a long restore tells while it runs, and what it does when part of it fails."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import write_stubs
from distrohopper.core.events import Level, Notice, Progress, StepStarted
from distrohopper.modules.apps import FlatpakAppsModule
from distrohopper.modules.homedata import ConfigModule
from distrohopper.storage.restic import ResticReader, restore_error

SNAPSHOT_ROOT = "/var/home/.distrohopper-snapshot/bob"


class FakeRestic:
    """restic restore that writes some files and reports errors for others."""

    def __init__(self, files: dict[str, str], errors: list[dict], rc: int):
        self.files, self.errors, self.rc = files, errors, rc
        self.args: list[str] = []

    def version(self):
        return (0, 18, 0)

    def stream_json(self, args, on_message):
        self.args = args
        target = Path(args[args.index("--target") + 1])
        for rel, text in self.files.items():
            (target / rel).parent.mkdir(parents=True, exist_ok=True)
            (target / rel).write_text(text)
        on_message({"message_type": "status", "percent_done": 1.0, "total_bytes": 10, "bytes_restored": 10})
        for err in self.errors:
            on_message(err)
        return self.rc


def _reader(tmp_path: Path, restic: FakeRestic) -> tuple[ResticReader, list[str]]:
    reader = object.__new__(ResticReader)
    logged: list[str] = []
    reader.restic = restic
    reader.runner = SimpleNamespace(_say=logged.append)
    reader.staging = tmp_path / "staging"
    reader.staging.mkdir()
    reader._snap = lambda category: ("0b1be2fa", SNAPSHOT_ROOT)
    return reader, logged


def test_restic_restore_keeps_the_files_that_worked(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    error = {
        "message_type": "error",
        "error": {"message": "lsetxattr security.selinux: operation not permitted"},
        "during": "restore",
        "item": "/.config/kdeglobals",
    }
    restic = FakeRestic({".config/plasmarc": "plasma", ".bashrc": "mine"}, [error, dict(error, item="/.bashrc")], 1)
    reader, logged = _reader(tmp_path, restic)
    res = reader.get_tree("config", [".config", ".bashrc"], home, [], tmp_path / "replaced", False)
    # One file failed: the others are put back anyway, and the window says which one and why.
    assert res.ok and res.partial
    assert (home / ".config/plasmarc").read_text() == "plasma" and (home / ".bashrc").read_text() == "mine"
    assert res.message == "~/.config/kdeglobals: lsetxattr security.selinux: operation not permitted (+1)"
    assert any("~/.config/kdeglobals" in line for line in logged)
    # Only the user.* attributes come back, as with rsync: SELinux labels of another system would fail.
    assert restic.args[restic.args.index("--include-xattr") + 1] == "user.*"


def test_restic_restore_that_restored_nothing_is_an_error(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    reader, _logged = _reader(tmp_path, FakeRestic({}, [], 1))
    res = reader.get_tree("config", [".config"], home, [], tmp_path / "replaced", False)
    assert not res.ok and res.message == "restic restore exit code 1"


def test_restic_error_paths_are_paths_of_the_home():
    msg = {"message_type": "error", "error": {"message": "boom"}, "item": f"{SNAPSHOT_ROOT}/.config/x"}
    assert restore_error(msg, (SNAPSHOT_ROOT,)) == "~/.config/x: boom"
    assert restore_error(dict(msg, item="/tmp/work/.local/y"), (SNAPSHOT_ROOT, "/tmp/work")) == "~/.local/y: boom"
    assert restore_error({"message_type": "error", "error": "plain"}) == "plain"


def test_flatpak_apps_are_installed_one_at_a_time(tmp_path, make_context):
    write_stubs(
        tmp_path / "stubs",
        {"flatpak": '#!/bin/sh\nfor a in "$@"; do case "$a" in org.b.Broken*) exit 1 ;; esac; done\nexit 0\n'},
    )
    lists = tmp_path / "lists"
    lists.mkdir()
    apps = [
        {"id": "org.a.Editor", "name": "Editor", "origin": "flathub", "installation": "user", "branch": "stable"},
        {"id": "org.b.Broken", "name": "Broken", "origin": "flathub", "installation": "user", "branch": "stable"},
    ]
    (lists / "flatpak.json").write_text(json.dumps({"apps": apps, "remotes": []}))
    home = tmp_path / "home"
    home.mkdir()
    ctx = make_context(home)
    ctx.copy = SimpleNamespace(lists=lists, manifest={})
    events = []
    ctx.events.connect(events.append)
    FlatpakAppsModule().restore_run(ctx, ["org.a.Editor", "org.b.Broken"], ctx.copy)
    details = [e.detail for e in events if isinstance(e, Progress) and e.detail]
    assert details == ["Installing Editor (1 of 2)", "Installing Broken (2 of 2)"]
    notices = [(e.level, e.text) for e in events if isinstance(e, Notice)]
    assert (Level.WARNING, "Flatpak app not installed: Broken") in notices
    assert (Level.OK, "1 Flatpak app installed") in notices


def test_system_flatpak_apps_ask_for_the_password_once(tmp_path, make_context):
    lists = tmp_path / "lists"
    lists.mkdir()
    apps = [
        {"id": f"org.x.App{i}", "name": f"App {i}", "origin": "flathub", "installation": "system"} for i in range(3)
    ]
    (lists / "flatpak.json").write_text(json.dumps({"apps": apps, "remotes": []}))
    home = tmp_path / "home"
    home.mkdir()
    ctx = make_context(home)
    ctx.copy = SimpleNamespace(lists=lists, manifest={})
    calls = []
    ctx.admin = lambda op, reason, **args: calls.append(args["refs"])  # None: the password was not given
    events = []
    ctx.events.connect(events.append)
    FlatpakAppsModule().restore_run(ctx, [a["id"] for a in apps], ctx.copy)
    assert calls == [["org.x.App0//stable"]]
    assert not [e for e in events if isinstance(e, Notice) and e.text.startswith("Flatpak app not installed")]


def test_plasma_comes_back_right_after_the_settings_even_on_failure(tmp_path, make_context):
    home = tmp_path / "home"
    home.mkdir()
    lists = tmp_path / "lists"
    lists.mkdir()
    ctx = make_context(home)

    def broken(*args, **kwargs):
        raise RuntimeError("restore failed")

    ctx.copy = SimpleNamespace(
        lists=lists,
        manifest={"source": {"distro_id": ctx.system.distro_id}},
        has_tree=lambda category: True,
        get_tree=broken,
    )
    ctx.state["plasma_stopped"] = True  # as stop_plasma leaves it on KDE
    with pytest.raises(RuntimeError):
        ConfigModule().restore_run(ctx, ["_base"], ctx.copy)
    assert "plasma_stopped" not in ctx.state


def test_status_panel_shows_activity_speed_and_time_left(monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from distrohopper.core import fmt
    from distrohopper.gui.widgets import runview

    _app = QApplication.instance() or QApplication([])
    clock = [1000.0]
    monkeypatch.setattr(runview.time, "monotonic", lambda: clock[0])
    view = runview.RunView()
    view.on_event(StepStarted("flatpak", "Flatpak app data"))
    mb = 1_000_000
    view.on_event(Progress(0.1, 100 * mb, 1000 * mb))
    assert view.detail.text().startswith("10%") and "/s" not in view.detail.text()
    clock[0] += 10
    view.on_event(Progress(0.2, 200 * mb, 1000 * mb))
    # 100 MB in 10 seconds: 10 MB/s, and 800 MB still to go.
    assert fmt.rate(10 * mb) in view.detail.text()
    assert fmt.duration(80) in view.detail.text()
    view.on_event(Progress(0.5, detail="Installing Editor (1 of 2)"))
    assert view.activity.text() == "Installing Editor (1 of 2)" and not view.activity.isHidden()
    view.on_event(StepStarted("next", "Next step"))
    assert view.activity.isHidden()
