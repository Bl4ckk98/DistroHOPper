"""The portable executable gives the system's environment back to the programs it starts."""

from __future__ import annotations

import sys

from distrohopper.core import frozen


def test_bundled_library_path_is_removed(monkeypatch):
    monkeypatch.setattr(sys, "_MEIPASS", "/tmp/_MEI123", raising=False)
    env = {
        "LD_LIBRARY_PATH": "/tmp/_MEI123",
        "_PYI_ARCHIVE_FILE": "/x",
        "QT_PLUGIN_PATH": "/tmp/_MEI123/PySide6/plugins",
        "PATH": "/usr/bin",
    }
    frozen.restore_environment(env)
    frozen.drop_qt_paths(env)
    assert env == {"PATH": "/usr/bin", "PYINSTALLER_RESET_ENVIRONMENT": "1"}


def test_original_library_path_is_restored(monkeypatch):
    monkeypatch.setattr(sys, "_MEIPASS", "/tmp/_MEI123", raising=False)
    env = {"LD_LIBRARY_PATH": "/tmp/_MEI123", "LD_LIBRARY_PATH_ORIG": "/opt/mine/lib", "QT_PLUGIN_PATH": "/opt/qt"}
    frozen.restore_environment(env)
    frozen.drop_qt_paths(env)
    assert env["LD_LIBRARY_PATH"] == "/opt/mine/lib" and env["QT_PLUGIN_PATH"] == "/opt/qt"


def test_sources_are_left_alone(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/somewhere")
    frozen.restore_environment()
    import os

    assert os.environ["LD_LIBRARY_PATH"] == "/somewhere"
