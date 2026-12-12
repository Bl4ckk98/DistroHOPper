"""Real encrypted repositories: incremental versions, retention, preview and restore."""

from __future__ import annotations

from conftest import needs
from distrohopper.core.model import Plan
from distrohopper.core.settings import Retention
from distrohopper.engine import runs
from distrohopper.storage import scan_folder
from distrohopper.storage.target import Target


@needs("restic")
def test_restic_versions_survive_retention_with_unchanged_categories(make_context, tmp_path):
    home = tmp_path / ".cache" / "old-home"
    home.mkdir(parents=True)
    (home / "Documents").mkdir()
    (home / "Documents/note.txt").write_text("first version")
    (home / ".config").mkdir()
    (home / ".config/example.conf").write_text("keep this category")
    disk = tmp_path / "disk"
    disk.mkdir()
    plan = Plan("export")
    plan.select("folders", "Documents", True)
    plan.select("config", "config", True)
    # Use the actual inventory item ids rather than assuming a category's UI layout.
    ctx = make_context(home)
    inventory = runs.export_inventory(ctx, sizes=False)
    plan = Plan.from_inventory(inventory)
    for category in list(plan.selected):
        if category not in ("folders", "config"):
            for item in list(plan.items(category)):
                plan.select(category, item, False)
    request = runs.ExportRequest(
        Target(str(disk)),
        plan,
        backend="restic",
        password="test-password-only",
        snapshot="never",
        secrets="skip",
        retention=Retention(last=1, daily=0, weekly=0, monthly=0),
    )
    first = runs.run_export(ctx, request)
    assert first.status in ("ok", "warning"), first.message
    first_reader = runs.open_copy(make_context(home), scan_folder(disk)[0], "test-password-only")
    first_version = first_reader.versions()[0].id
    config_snapshot = first_reader.categories()["config"]["snapshot"]
    (home / "Documents/note.txt").write_text("second version, different length")
    second_ctx = make_context(home)
    for item in list(plan.items("config")):
        plan.select("config", item, False)
    request.retention.last = 2
    second = runs.run_export(second_ctx, request)
    assert second.status in ("ok", "warning"), second.message
    reader = runs.open_copy(make_context(home), scan_folder(disk)[0], "test-password-only")
    assert len(reader.versions()) == 2
    assert reader.categories()["config"]["snapshot"] == config_snapshot
    # A third copy removes the oldest metadata snapshot, but not the old config data.
    third = runs.run_export(make_context(home), request)
    assert third.status in ("ok", "warning"), third.message
    reader = runs.open_copy(make_context(home), scan_folder(disk)[0], "test-password-only")
    assert len(reader.versions()) == 2
    assert first_version not in {v.id for v in reader.versions()}
    assert reader.restic.check(100).ok
    new_home = tmp_path / "new-home"
    new_home.mkdir()
    restore_ctx = make_context(new_home)
    inventory = runs.restore_inventory(restore_ctx, reader)
    restore_plan = Plan.from_inventory(inventory)
    for category in list(restore_plan.selected):
        if category not in ("folders", "config"):
            for item in list(restore_plan.items(category)):
                restore_plan.select(category, item, False)
    preview_ctx = make_context(new_home, dry_run=True)
    preview = runs.run_restore(preview_ctx, reader, restore_plan)
    assert preview.status in ("ok", "warning")
    assert not (new_home / "Documents/note.txt").exists()
    restored = runs.run_restore(restore_ctx, reader, restore_plan)
    assert restored.status in ("ok", "warning"), restored.message
    assert (new_home / "Documents/note.txt").read_text() == "second version, different length"
    assert (new_home / ".config/example.conf").read_text() == "keep this category"
