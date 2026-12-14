"""A whole migration on fake homes: copy to a mirror, preview, restore elsewhere, undo."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from conftest import needs
from distrohopper.core.events import Notice
from distrohopper.core.history import History
from distrohopper.core.model import Plan
from distrohopper.engine import runs
from distrohopper.storage import scan_folder
from distrohopper.storage.target import Target


def _files(home: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        p = home / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)


def _old_source(tmp_path: Path) -> Path:
    home = tmp_path / "old" / "bob"
    _files(
        home,
        {
            ".config/app/settings.conf": f'path={home}/Documents\nother=/x/{home.name}by/keep\nquoted="{home}"\nlonger={home}by/x\n',
            ".config/app/Cache/junk": "junk",
            ".bashrc": "# old bashrc\nalias ll='ls -l'\n",
            ".ssh/id_ed25519": "PRIVATE",
            ".ssh/id_ed25519.pub": "PUBLIC",
            "Documents/report.txt": "report",
            "notes.txt": "loose file",
            ".var/app/org.example.App/config/a.conf": "flatpak data",
            ".var/app/org.example.App/cache/big": "cache",
        },
    )
    os.chmod(home / ".ssh", 0o700)
    return home


@needs("rsync", "gpg")
def test_mirror_backup_restore_and_undo(tmp_path, make_context):
    old_home = _old_source(tmp_path)
    disk = tmp_path / "disk"
    disk.mkdir()

    # ------------------------------------------------------------ copy
    ctx = make_context(old_home, host="bob-pc")
    inv = runs.export_inventory(ctx)
    plan = Plan.from_inventory(inv)
    assert plan.has("config", "_rest") and plan.has("secrets", ".ssh") and plan.has("folders", "Documents")
    assert not plan.has("flatpak", "org.example.App")  # data of an app that is not installed: off by default
    plan.select("flatpak", "org.example.App")
    req = runs.ExportRequest(
        target=Target(str(disk)), plan=plan, backend="mirror", password="segreto123", inventory=inv
    )
    out = runs.run_export(ctx, req)
    assert out.status in ("ok", "warning"), [n.text for n in out.report.errors + out.report.warnings]
    copy_dir = disk / "distrohopper-bob-pc"
    manifest = json.loads((copy_dir / "manifest.json").read_text())
    assert manifest["format"] == 3 and manifest["backend"] == "mirror"
    assert (copy_dir / "data/config/.config/app/settings.conf").is_file()
    assert not (copy_dir / "data/config/.config/app/Cache").exists()
    assert not (copy_dir / "data/flatpak/.var/app/org.example.App/cache").exists()
    assert (copy_dir / "data/folders/notes.txt").is_file()
    assert (copy_dir / "secure/secrets.tar.gpg").is_file() and not (copy_dir / "data/secrets").exists()
    assert b"PRIVATE" not in (copy_dir / "secure/secrets.tar.gpg").read_bytes()
    assert (copy_dir / "lists/packages.json").is_file()

    # A second run with a deselected folder removes it from the mirror and keeps it in versions/.
    time.sleep(1.1)
    plan.select("folders", "Documents", False)
    ctx2 = make_context(old_home, host="bob-pc")
    out2 = runs.run_export(
        ctx2,
        runs.ExportRequest(
            target=Target(str(disk)),
            plan=plan,
            backend="mirror",
            password="segreto123",
            inventory=runs.export_inventory(ctx2),
        ),
    )
    assert out2.status in ("ok", "warning")
    assert not (copy_dir / "data/folders/Documents").exists()
    assert list((copy_dir / "versions").glob("*/folders/Documents/report.txt"))

    # ------------------------------------------------------------ find and open on the new computer
    found = scan_folder(disk)
    assert len(found) == 1 and found[0].host == "bob-pc" and found[0].encrypted
    new_home = tmp_path / "new" / "alice"
    _files(new_home, {".bashrc": "# bashrc of the new system\n"})
    os.utime(new_home / ".bashrc", (time.time() - 86400, time.time() - 86400))

    preview_ctx = make_context(new_home, dry_run=True, host="alice-pc")
    try:
        runs.open_copy(preview_ctx, found[0], "wrong")
        raise AssertionError("a wrong password must be refused")
    except runs.PasswordNeeded:
        pass
    copy = runs.open_copy(preview_ctx, found[0], "segreto123")
    rinv = runs.restore_inventory(preview_ctx, copy)
    rplan = Plan.from_inventory(rinv)
    assert rplan.has("config", "_base") and rplan.has("secrets", ".ssh") and rplan.has("checks", "paths")
    notices: list[Notice] = []
    preview_ctx.events.connect(lambda ev: notices.append(ev) if isinstance(ev, Notice) else None)
    pout = runs.run_restore(preview_ctx, copy, rplan)
    assert pout.status in ("ok", "warning"), [n.text for n in pout.report.errors]
    assert (new_home / ".bashrc").read_text() == "# bashrc of the new system\n"  # a preview changes nothing
    assert not (new_home / ".config/app").exists() and not (new_home / ".ssh").exists()

    # ------------------------------------------------------------ restore
    ctx3 = make_context(new_home, host="alice-pc")
    copy3 = runs.open_copy(ctx3, found[0], "segreto123")
    rinv3 = runs.restore_inventory(ctx3, copy3)
    out3 = runs.run_restore(ctx3, copy3, Plan.from_inventory(rinv3))
    assert out3.status in ("ok", "warning"), [n.text for n in out3.report.errors]
    conf = (new_home / ".config/app/settings.conf").read_text()
    assert f"path={new_home}/Documents" in conf
    assert f'quoted="{new_home}"' in conf
    assert f"longer={old_home}by/x" in conf  # /home/bob is not a prefix of /home/bobby
    assert (new_home / ".ssh/id_ed25519").read_text() == "PRIVATE"
    assert oct((new_home / ".ssh").stat().st_mode & 0o777) == "0o700"
    assert (new_home / ".var/app/org.example.App/config/a.conf").is_file()
    assert (new_home / "notes.txt").is_file()
    assert (new_home / ".bashrc").read_text().startswith("# old bashrc")
    replaced = Path(out3.details["replaced"])
    assert (replaced / ".bashrc").read_text() == "# bashrc of the new system\n"

    # ------------------------------------------------------------ undo
    rec = next(r for r in History(ctx3.paths).all() if r.kind == "restore")
    ctx4 = make_context(new_home, host="alice-pc")
    runs.undo_restore(ctx4, rec)
    assert (new_home / ".bashrc").read_text() == "# bashrc of the new system\n"


@needs("rsync")
def test_copy_without_password_keeps_secrets_private(tmp_path, make_context):
    home = _old_source(tmp_path)
    disk = tmp_path / "disk"
    disk.mkdir()
    ctx = make_context(home)
    inv = runs.export_inventory(ctx)
    out = runs.run_export(
        ctx,
        runs.ExportRequest(
            target=Target(str(disk)), plan=Plan.from_inventory(inv), backend="mirror", secrets="plain", inventory=inv
        ),
    )
    assert out.status in ("ok", "warning")
    tar = disk / "distrohopper-pc/secure/secrets.tar"
    assert tar.is_file() and oct(tar.stat().st_mode & 0o777) == "0o600"
    assert oct((disk / "distrohopper-pc").stat().st_mode & 0o777) == "0o700"


def test_fat_disks_are_refused(tmp_path, make_context):
    from conftest import write_stubs

    home = _old_source(tmp_path)
    disk = tmp_path / "fat"
    disk.mkdir()
    ctx = make_context(home)
    write_stubs(tmp_path / "stubs", {"findmnt": "#!/bin/sh\necho vfat\n"})
    ctx.runner.forget()
    out = runs.run_export(
        ctx, runs.ExportRequest(target=Target(str(disk)), plan=Plan("export"), backend="mirror", secrets="plain")
    )
    assert out.status == "error" and "FAT32" in out.message


@needs("rsync")
def test_mirror_round_trip_preserves_user_attributes_and_hardlinks(tmp_path):
    import pytest

    from distrohopper.core.runner import Runner
    from distrohopper.storage.base import new_manifest
    from distrohopper.storage.mirror import MirrorReader, MirrorWriter

    home = tmp_path / "old"
    (home / "Documents").mkdir(parents=True)
    original = home / "Documents/note.txt"
    original.write_text("note")
    try:
        os.setxattr(original, "user.distrohopper-test", b"fake-tag")
    except OSError:
        pytest.skip("file system has no user extended attributes")
    os.link(original, home / "Documents/second-name.txt")
    disk = tmp_path / "disk"
    disk.mkdir()
    writer = MirrorWriter(Target(str(disk)), "distrohopper-pc", Runner())
    writer.open()
    assert writer.put_tree("folders", home, ["Documents"], []).ok
    writer.commit(new_manifest({"host": "pc"}, "mirror"))
    new_home = tmp_path / "new"
    new_home.mkdir()
    reader = MirrorReader(writer.root, Runner())
    reader.load(tmp_path / "staging")
    result = reader.get_tree("folders", ["Documents"], new_home, [], tmp_path / "replaced", False)
    assert result.ok
    restored = new_home / "Documents/note.txt"
    assert os.getxattr(restored, "user.distrohopper-test") == b"fake-tag"
    assert restored.stat().st_ino == (new_home / "Documents/second-name.txt").stat().st_ino


@needs("rsync")
def test_a_large_item_left_out_is_not_offered_back(tmp_path, make_context, monkeypatch):
    from distrohopper.modules import homedata

    monkeypatch.setattr(homedata, "LARGE_ITEM", 1000)
    old_home = tmp_path / "old" / "bob"
    _files(old_home, {".config/app/a.conf": "a", ".bigapp/data": "x" * 5000, ".small": "s"})
    disk = tmp_path / "disk"
    disk.mkdir()
    ctx = make_context(old_home, host="bob-pc")
    inv = runs.export_inventory(ctx)
    plan = Plan.from_inventory(inv)
    assert plan.has("config", ".bigapp")
    plan.select("config", ".bigapp", False)
    out = runs.run_export(
        ctx, runs.ExportRequest(target=Target(str(disk)), plan=plan, backend="mirror", secrets="skip", inventory=inv)
    )
    assert out.status in ("ok", "warning"), [n.text for n in out.report.errors]
    copy_dir = disk / "distrohopper-bob-pc"
    manifest = json.loads((copy_dir / "manifest.json").read_text())
    roots = manifest["categories"]["config"]["roots"]
    assert ".small" in roots and ".bigapp" not in roots
    assert not (copy_dir / "data/config/.bigapp").exists()

    # Copies made before listed it anyway: the restore does not offer what the copy does not hold.
    roots.append(".bigapp")
    (copy_dir / "manifest.json").write_text(json.dumps(manifest))
    new_home = tmp_path / "new" / "alice"
    new_home.mkdir(parents=True)
    rctx = make_context(new_home, dry_run=True, host="alice-pc")
    copy = runs.open_copy(rctx, scan_folder(disk)[0])
    ids = {i.id for i in runs.restore_inventory(rctx, copy).section("config").items}
    assert ".small" in ids and ".bigapp" not in ids
