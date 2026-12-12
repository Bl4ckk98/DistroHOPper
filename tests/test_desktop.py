"""Desktop and system settings: what is saved and what comes back.

Covers KDE Plasma, GNOME (dconf), Xfce and Hyprland user settings, the
keyboard layout of the desktop, the picture on the login screen, the login
screen configuration and the warning when the new system uses another desktop.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import pytest

from conftest import needs, write_stubs
from distrohopper.core.events import Emitter
from distrohopper.core.model import Default, Plan
from distrohopper.engine import runs
from distrohopper.privileged.client import HelperClient, HelperError
from distrohopper.storage import scan_folder
from distrohopper.storage.target import Target
from distrohopper.system.info import desktop_name
from distrohopper.system.packages import PackageManager

DESKTOP_FILES = {
    # KDE Plasma
    ".config/kdeglobals": "[General]\nColorScheme=BreezeDark\n[KDE]\nLookAndFeelPackage=org.kde.breezedark.desktop\n",
    ".config/plasma-org.kde.plasma.desktop-appletsrc": "[Containments][1]\nplugin=org.kde.panel\n",
    ".config/kwinrc": "[Windows]\nFocusPolicy=FocusFollowsMouse\n",
    ".config/kxkbrc": "[Layout]\nLayoutList=it,us\n",
    ".config/kglobalshortcutsrc": "[kwin]\nExpose=Meta+Tab,none,Expose\n",
    ".local/share/plasma/look-and-feel/my.theme/metadata.json": "{}",
    ".local/share/color-schemes/Mine.colors": "[General]\n",
    ".local/share/konsole/Work.profile": "[Appearance]\nFont=Fira Code,11\n",
    ".local/state/plasmashellstaterc": "[State]\n",
    # GNOME, Xfce, Hyprland and GTK
    ".config/gtk-3.0/settings.ini": "[Settings]\ngtk-theme-name=Adwaita-dark\n",
    ".config/xfce4/xfconf/xfce-perchannel-xml/xfwm4.xml": "<channel name='xfwm4'/>\n",
    ".config/hypr/hyprland.conf": "monitor=,preferred,auto,1\n",
    ".local/share/gnome-shell/extensions/x@y/metadata.json": "{}",
    ".local/share/fonts/Custom.ttf": "font",
    ".face": "PNG",
}


def _home(root: Path) -> Path:
    for rel, text in DESKTOP_FILES.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return root


DCONF = """#!/bin/sh
case "$1" in
  dump) printf "[org/gnome/desktop/interface]\\ncolor-scheme='prefer-dark'\\n" ;;
  load) cat > "$DCONF_LOADED" ;;
  *) exit 1 ;;
esac
"""


@needs("rsync")
def test_desktop_settings_survive_a_migration(tmp_path, make_context, monkeypatch):
    loaded = tmp_path / "dconf-loaded.ini"
    monkeypatch.setenv("DCONF_LOADED", str(loaded))
    write_stubs(tmp_path / "stubs", {"dconf": DCONF})
    old = _home(tmp_path / "old" / "ada")
    disk = tmp_path / "disk"
    disk.mkdir()
    ctx = make_context(old, host="vecchio")
    ctx.runner.env["DCONF_LOADED"] = str(loaded)
    inv = runs.export_inventory(ctx)
    out = runs.run_export(
        ctx,
        runs.ExportRequest(
            target=Target(str(disk)), plan=Plan.from_inventory(inv), backend="mirror", secrets="plain", inventory=inv
        ),
    )
    assert out.status in ("ok", "warning"), [n.text for n in out.report.errors]
    copy_dir = disk / "distrohopper-vecchio"
    assert "color-scheme='prefer-dark'" in (copy_dir / "lists/dconf.ini").read_text()
    assert json.loads((copy_dir / "lists/desktop.json").read_text())["desktop"] == ""

    new = tmp_path / "new" / "ada"
    new.mkdir(parents=True)
    rctx = make_context(new, host="nuovo")
    rctx.runner.env["DCONF_LOADED"] = str(loaded)
    found = scan_folder(disk)[0]
    reader = runs.open_copy(rctx, found)
    rinv = runs.restore_inventory(rctx, reader)
    rout = runs.run_restore(rctx, reader, Plan.from_inventory(rinv))
    assert rout.status in ("ok", "warning"), [n.text for n in rout.report.errors]
    for rel, text in DESKTOP_FILES.items():
        assert (new / rel).read_text() == text, rel
    assert "color-scheme='prefer-dark'" in loaded.read_text()  # GNOME settings go through dconf load


def test_desktop_names():
    assert desktop_name("KDE") == "KDE Plasma"
    assert desktop_name("ubuntu:GNOME") == "GNOME"
    assert desktop_name("X-Cinnamon") == "Cinnamon"
    assert desktop_name("Hyprland") == "Hyprland"
    assert desktop_name("") == ""


class _Copy:
    backend = "mirror"
    target = None

    def __init__(self, lists: Path, manifest: dict):
        self.lists = lists
        self.manifest = manifest

    def categories(self):
        return self.manifest.get("categories", {})

    def has_tree(self, cat):
        return cat in self.categories()

    def roots(self, cat):
        return []

    def encrypted_parts(self):
        return []


def test_system_section_offers_keyboard_and_login_picture(tmp_path, make_context):
    from distrohopper.modules.system import SystemModule

    lists = tmp_path / "lists"
    lists.mkdir()
    (lists / "settings.json").write_text(
        json.dumps({"x11_layout": "it", "x11_variant": "nodeadkeys", "x11_model": "pc105"})
    )
    (lists / "desktop.json").write_text(json.dumps({"desktop": "KDE", "avatar": "avatar"}))
    (lists / "avatar").write_bytes(b"\x89PNG\r\n\x1a\n....")
    home = tmp_path / "home"
    home.mkdir()
    ctx = make_context(home)
    copy = _Copy(lists, {"source": {"home": str(home)}})
    ctx.copy = copy
    section = SystemModule().restore_inventory(ctx, copy)
    ids = {i.id: i for i in section.items}
    assert "x11keymap" in ids and "nodeadkeys" in ids["x11keymap"].label
    assert ids["avatar"].default == Default.ON
    ctx.state["plan"] = Plan("restore", selected={"system": ["x11keymap", "avatar"]})
    SystemModule().restore_run(ctx, ["x11keymap", "avatar"], copy)
    root = tmp_path / "root"
    assert (root / f"var/lib/AccountsService/icons/{ctx.system.user}").read_bytes().startswith(b"\x89PNG")
    user_file = (root / f"var/lib/AccountsService/users/{ctx.system.user}").read_text()
    assert f"Icon=/var/lib/AccountsService/icons/{ctx.system.user}" in user_file


def test_restore_warns_when_the_desktop_changes(tmp_path, make_context):
    home = tmp_path / "home"
    home.mkdir()
    ctx = make_context(home)
    ctx.system.desktop = "GNOME"
    lists = tmp_path / "lists"
    lists.mkdir()
    copy = _Copy(lists, {"source": {"desktop": "KDE", "distro_id": ctx.system.distro_id}})
    copy.backend = "mirror"
    inv = runs.restore_inventory(ctx, copy)
    assert any("KDE Plasma" in n and "GNOME" in n for n in inv.notices)


@pytest.fixture
def helper(tmp_path):
    root = tmp_path / "root"
    (root / "etc").mkdir(parents=True)
    client = HelperClient(Emitter(cancel=threading.Event()), env={**os.environ, "DISTROHOPPER_TEST_ROOT": str(root)})
    yield client, root, tmp_path
    client.close()


def test_login_screen_files_and_pictures_are_checked(helper):
    client, root, tmp = helper
    src = tmp / "files"
    src.mkdir()
    (src / "sddm").write_text("[Theme]\nCurrent=breeze\n")
    client.call("etc.install", path="/etc/sddm.conf", source=str(src / "sddm"))
    assert (root / "etc/sddm.conf").read_text().startswith("[Theme]")
    (src / "notimage").write_text("#!/bin/sh\nrm -rf /\n")
    with pytest.raises(HelperError, match="not a PNG"):
        client.call("user.avatar", source=str(src / "notimage"))
    with pytest.raises(HelperError, match="bad keyboard layout"):
        client.call("system.settings", x11_keymap={"layout": "it; rm -rf /"})
    assert "x11_keymap" in client.call("system.settings", x11_keymap={"layout": "it", "variant": "nodeadkeys"})["done"]


def test_changed_package_files_are_found(tmp_path, make_context):
    write_stubs(
        tmp_path / "stubs",
        {
            "rpm": "#!/bin/sh\n[ \"$1\" = -Vf ] || exit 1\necho 'S.5......  c /etc/sddm.conf'\necho '.......T.  c /etc/other'\n",
        },
    )
    home = tmp_path / "home"
    home.mkdir()
    ctx = make_context(home)
    pm = PackageManager("dnf", ctx.runner)
    assert pm.modified(["/etc/sddm.conf", "/etc/gdm/custom.conf"]) == {"/etc/sddm.conf"}
