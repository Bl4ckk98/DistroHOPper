"""AppImages and their data: the Nextcloud desktop client kept as an AppImage."""

from __future__ import annotations

import json
import os
from pathlib import Path

from conftest import needs, write_stubs
from distrohopper.core.model import Default, Plan
from distrohopper.engine import runs
from distrohopper.modules import lists as lists_module
from distrohopper.modules.apps import ProgramsModule
from distrohopper.storage import scan_folder
from distrohopper.storage.target import Target
from distrohopper.system import appimage

APPIMAGE = b"\x7fELF\x02\x01\x01\x00AI\x02" + b"\x00" * (600 * 1024)


def _nextcloud_home(home: Path) -> Path:
    files = {
        "Applications/Nextcloud-3.15.3-x86_64.AppImage": APPIMAGE,
        ".config/Nextcloud/nextcloud.cfg": (
            "[Accounts]\n0\\url=https://cloud.example.org\n0\\dav_user=anna\n"
            f"0\\Folders\\1\\localPath={home}/Nextcloud/\n0\\Folders\\1\\journalPath=.sync_0a1b2c.db\n"
        ).encode(),
        "Nextcloud/.sync_0a1b2c.db": b"SQLite format 3\x00journal",
        "Nextcloud/Documenti/fattura.pdf": b"%PDF-1.7",
        ".config/autostart/com.nextcloud.desktopclient.nextcloud.desktop": (
            f"[Desktop Entry]\nName=Nextcloud\nExec={home}/Applications/Nextcloud-3.15.3-x86_64.AppImage --background\n"
        ).encode(),
        ".local/share/applications/appimagekit_nextcloud.desktop": (
            f"[Desktop Entry]\nName=Nextcloud\nExec={home}/Applications/Nextcloud-3.15.3-x86_64.AppImage\n"
        ).encode(),
        ".local/share/kwalletd/kdewallet.kwl": b"KWALLET",
    }
    for rel, data in files.items():
        p = home / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    os.chmod(home / "Applications/Nextcloud-3.15.3-x86_64.AppImage", 0o755)
    return home


def test_appimages_are_recognised_by_their_content(tmp_path):
    home = tmp_path / "home"
    (home / "Scaricati").mkdir(parents=True)
    (home / "Scaricati/tool").write_bytes(APPIMAGE)  # no suffix: recognised by the AppImage signature
    (home / "Scaricati/plain.bin").write_bytes(b"\x7fELF" + b"\x00" * (600 * 1024))
    (home / ".cache/x").mkdir(parents=True)
    (home / ".cache/x/cached.AppImage").write_bytes(APPIMAGE)
    found = [a.path for a in appimage.find(home)]
    assert found == ["Scaricati/tool"]


def test_copy_warns_about_appimages_left_out():
    plan = Plan("export", selected={"folders": ["Documenti"], "config": ["_rest"]})
    assert lists_module.appimage_covered(".local/bin/tool.AppImage", plan)
    assert lists_module.appimage_covered("Documenti/x.AppImage", plan)
    assert not lists_module.appimage_covered("Applications/x.AppImage", plan)
    assert not lists_module.appimage_covered("loose.AppImage", plan)


def test_restore_offers_the_fuse2_library(tmp_path, make_context, monkeypatch):
    write_stubs(tmp_path / "stubs", {"pacman": '#!/bin/sh\n[ "$1" = -Slq ] && echo fuse2\nexit 0\n'})
    lists = tmp_path / "lists"
    lists.mkdir()
    (lists / "packages.json").write_text(json.dumps({"family": "fedora", "user_installed": []}))
    (lists / "appimages.json").write_text(
        json.dumps([{"path": "Applications/Nextcloud.AppImage", "name": "Nextcloud", "size": 1}])
    )
    home = tmp_path / "home"
    home.mkdir()
    ctx = make_context(home, distro_id="arch")
    ctx.system.package_manager, ctx.system.family = "pacman", "arch"
    monkeypatch.setattr(appimage, "has_library", lambda soname, *a: False)

    class Copy:
        backend = "mirror"

        def __init__(self):
            self.manifest = {"source": {"family": "fedora"}, "categories": {}}

        def categories(self):
            return {}

    copy = Copy()
    ctx.copy = copy
    ctx.copy.lists = lists
    monkeypatch.setattr(type(ctx), "lists", property(lambda self: lists))
    section = ProgramsModule().restore_inventory(ctx, copy)
    ids = {i.id: i for i in section.items}
    assert ids["lib:fuse2"].default == Default.ON and "Nextcloud" in ids["lib:fuse2"].note
    assert ids["info:appimages"].default == Default.INFO


@needs("rsync")
def test_nextcloud_appimage_comes_back_connected(tmp_path, make_context):
    old = _nextcloud_home(tmp_path / "var/home/anna")  # Bazzite keeps homes in /var/home
    disk = tmp_path / "disk"
    disk.mkdir()
    ctx = make_context(old, host="bazzite")
    inv = runs.export_inventory(ctx)
    plan = Plan.from_inventory(inv)
    assert plan.has("folders", "Applications") and plan.has("folders", "Nextcloud")
    out = runs.run_export(
        ctx,
        runs.ExportRequest(
            target=Target(str(disk)), plan=plan, backend="mirror", password="password-lunga", inventory=inv
        ),
    )
    assert out.status in ("ok", "warning"), [n.text for n in out.report.errors]
    copy_dir = disk / "distrohopper-bazzite"
    saved = json.loads((copy_dir / "lists/appimages.json").read_text())
    assert [a["path"] for a in saved] == ["Applications/Nextcloud-3.15.3-x86_64.AppImage"]

    new = tmp_path / "home/anna"  # CachyOS keeps homes in /home
    new.mkdir(parents=True)
    rctx = make_context(new, host="cachyos", distro_id="arch")
    reader = runs.open_copy(rctx, scan_folder(disk)[0], "password-lunga")
    rinv = runs.restore_inventory(rctx, reader)
    rout = runs.run_restore(rctx, reader, Plan.from_inventory(rinv))
    assert rout.status in ("ok", "warning"), [n.text for n in rout.report.errors]

    image = new / "Applications/Nextcloud-3.15.3-x86_64.AppImage"
    assert image.read_bytes() == APPIMAGE and os.access(image, os.X_OK)
    cfg = (new / ".config/Nextcloud/nextcloud.cfg").read_text()
    assert f"localPath={new}/Nextcloud/" in cfg and "dav_user=anna" in cfg  # same account, folder at the new path
    assert (new / "Nextcloud/.sync_0a1b2c.db").read_bytes().startswith(b"SQLite")  # the sync state: no full resync
    assert (new / "Nextcloud/Documenti/fattura.pdf").is_file()
    autostart = (new / ".config/autostart/com.nextcloud.desktopclient.nextcloud.desktop").read_text()
    assert f"Exec={new}/Applications/Nextcloud-3.15.3-x86_64.AppImage --background" in autostart
    assert (new / ".local/share/applications/appimagekit_nextcloud.desktop").is_file()  # not disabled: it exists
    assert (new / ".local/share/kwalletd/kdewallet.kwl").read_bytes() == b"KWALLET"  # the login token lives here
