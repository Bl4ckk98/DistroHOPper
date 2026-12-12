"""Regressions for cancellation, reader reuse, retention and scheduled launches."""

from __future__ import annotations

import json
import sys
import threading
import time

import pytest

from distrohopper.core.events import Cancelled
from distrohopper.core.runner import Result, Runner
from distrohopper.core.settings import Job, Retention
from distrohopper.engine import runs, schedule
from distrohopper.storage.base import new_manifest
from distrohopper.storage.restic import Restic, ResticError


def test_query_cancels_a_silent_process(tmp_path):
    cancel = threading.Event()
    runner = Runner(cancel=cancel)
    timer = threading.Timer(0.2, cancel.set)
    timer.start()
    started = time.monotonic()
    try:
        with pytest.raises(Cancelled):
            runner.query([sys.executable, "-c", "import time; time.sleep(60)"], timeout=None)
    finally:
        timer.cancel()
    assert time.monotonic() - started < 3


def test_query_timeout_and_binary_input():
    runner = Runner()
    out = runner.query(
        [sys.executable, "-c", "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"], input=b"\xffabc"
    )
    assert out.rc == 0 and out.out == "\ufffdabc"
    assert runner.query([sys.executable, "-c", "import time; time.sleep(60)"], timeout=0.1).rc == 124


def test_restore_rebinds_preview_reader(make_context, tmp_path):
    from distrohopper.core.model import Plan
    from distrohopper.storage import scan_folder
    from distrohopper.storage.mirror import MirrorWriter
    from distrohopper.storage.target import Target

    home = tmp_path / "new-home"
    home.mkdir()
    (home / "Documents").mkdir()
    dest = tmp_path / "copies"
    dest.mkdir()
    writer = MirrorWriter(Target(str(dest)), "distrohopper-pc", Runner())
    writer.open()
    manifest = new_manifest({"host": "pc"}, "mirror")
    writer.commit(manifest)
    preview = make_context(home, dry_run=True)
    reader = runs.open_copy(preview, scan_folder(dest)[0])
    actual = make_context(home)
    result = runs.run_restore(actual, reader, Plan("restore"))
    assert result.status == "ok"
    assert reader.runner is actual.runner and reader.rsync.runner is actual.runner
    assert not reader.runner.dry_run


def test_snapshot_is_removed_after_interrupted_export(make_context, tmp_path, monkeypatch):
    from distrohopper.core.model import Plan
    from distrohopper.snapshot.btrfs import SnapshotPlan
    from distrohopper.storage.target import Target

    home = tmp_path / "home"
    home.mkdir()
    ctx = make_context(home)
    snapshot = SnapshotPlan(home, home / ".snapshot", home / ".snapshot", True)
    removed = []

    def fail(context, request):
        context.state["active_snapshot"] = snapshot
        context.events.cancel_event.set()
        raise Cancelled()

    def cleanup(context, active):
        assert not context.runner.cancel.is_set()
        removed.append(active)

    monkeypatch.setattr(runs, "_do_export", fail)
    monkeypatch.setattr(runs, "_drop_snapshot", cleanup)
    outcome = runs.run_export(ctx, runs.ExportRequest(Target(str(tmp_path)), Plan("export")))
    assert outcome.status == "cancelled"
    assert removed == [snapshot]
    assert ctx.runner.cancel.is_set()
    assert ctx.source_root == home


class RetentionRunner(Runner):
    def __init__(self, broken=False):
        super().__init__()
        self.deleted = []
        self.broken = broken

    def query(self, args, **kwargs):
        command = args[1]
        if command == "forget":
            assert "distrohopper,cat:meta" in args
            data = [{"keep": [{"id": "meta-new", "paths": ["/stage/meta"]}], "remove": [{"id": "meta-old"}]}]
        elif command == "dump":
            if self.broken:
                return Result(1, "", "read failed")
            data = {
                "categories": {"config": {"snapshot": "config-old"}},
                "streams": {"containers/image.tar": "stream-old"},
            }
        elif command == "snapshots":
            data = [
                {"id": name, "tags": ["distrohopper", tag]}
                for name, tag in [
                    ("meta-new", "cat:meta"),
                    ("meta-old", "cat:meta"),
                    ("config-old", "cat:config"),
                    ("stream-old", "stream:containers/image.tar"),
                    ("unused", "cat:folders"),
                ]
            ]
        else:
            raise AssertionError(args)
        return Result(0, json.dumps(data))

    def run(self, args, **kwargs):
        self.deleted = args[3:]
        return Result(0)


def test_retention_keeps_old_categories_referenced_by_new_manifest():
    runner = RetentionRunner()
    result = Restic("restic", "/test", runner, "test-password").forget(Retention(last=1))
    assert result.ok
    assert set(runner.deleted) == {"meta-old", "unused"}


def test_retention_does_not_delete_on_unreadable_manifest():
    runner = RetentionRunner(broken=True)
    with pytest.raises(ResticError):
        Restic("restic", "/test", runner, "test-password").forget(Retention(last=1))
    assert not runner.deleted


def test_schedule_escapes_paths_and_rejects_job_id_injection(make_context, tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    ctx = make_context(home)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setattr(sys, "executable", "/opt/My Program/50%/python")
    job = Job("copy-test", "My copy\n[Service]\nExecStart=bad %i", "/backup", schedule="daily")
    schedule.write_units(ctx.paths, job)
    service = (schedule.unit_dir(ctx.paths) / "distrohopper@.service").read_text()
    timer = (schedule.unit_dir(ctx.paths) / schedule.timer_name(job)).read_text()
    assert '"/opt/My Program/50%%/python" -m distrohopper' in service
    assert "\nExecStart=bad" not in timer and "bad %%i" in timer
    with pytest.raises(ValueError):
        schedule.write_units(ctx.paths, Job("../../unsafe", "bad", "/backup"))


def test_undo_rejects_missing_or_foreign_originals(make_context, tmp_path):
    from distrohopper.core.history import RunRecord

    home = tmp_path / "home"
    home.mkdir()
    ctx = make_context(home)
    record = RunRecord("test", "restore", "test restore", 1)
    with pytest.raises(runs.RunError):
        runs.undo_restore(ctx, record)
    outside = tmp_path / "unrelated"
    outside.mkdir()
    (outside / "important.txt").write_text("keep")
    record.details["replaced"] = str(outside)
    with pytest.raises(runs.RunError):
        runs.undo_restore(ctx, record)
    assert (outside / "important.txt").read_text() == "keep"


def test_failed_undo_preserves_remaining_originals(make_context, tmp_path, monkeypatch):
    from distrohopper.core.history import RunRecord
    from distrohopper.storage import merge
    from distrohopper.storage.base import TreeResult

    home = tmp_path / "home"
    home.mkdir()
    ctx = make_context(home)
    originals = ctx.paths.replaced / "earlier-run"
    originals.mkdir(parents=True)
    (originals / "important.txt").write_text("original")
    record = RunRecord("test", "restore", "test restore", 1, details={"replaced": str(originals)})
    monkeypatch.setattr(merge, "merge_tree", lambda *_args, **_kwargs: TreeResult(partial=True, message="disk full"))
    result = runs.undo_restore(ctx, record)
    assert result.status == "error"
    assert (originals / "important.txt").read_text() == "original"


def test_failed_category_is_an_error_not_a_completed_copy(make_context, tmp_path):
    from distrohopper.modules.base import report_tree
    from distrohopper.storage.base import TreeResult

    home = tmp_path / "home"
    home.mkdir()
    ctx = make_context(home)
    report_tree(ctx, "Documents", TreeResult(ok=False, message="disk full"))
    assert ctx.events.report.status == "error"


def test_portable_program_is_saved_beside_copy(make_context, tmp_path, monkeypatch):
    from distrohopper.storage.target import Target

    home = tmp_path / "home"
    home.mkdir()
    ctx = make_context(home)
    binary = tmp_path / "program"
    binary.write_bytes(b"fake executable for this test")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(binary))
    monkeypatch.setattr(runs, "restic_for", lambda _ctx: None)
    runs._save_program(ctx, Target(str(tmp_path)), "distrohopper-pc")
    saved = tmp_path / "distrohopper-pc.program/distrohopper"
    assert saved.read_bytes() == binary.read_bytes()
    assert saved.stat().st_mode & 0o100


def test_languages_work_when_bundle_has_no_catalog_directory(tmp_path, monkeypatch):
    from distrohopper.core import i18n

    monkeypatch.setattr(i18n.resources, "files", lambda _package: tmp_path / "not-shipped")
    assert i18n.available_languages() == ["en"]
    assert i18n.setup("it") == "en"
