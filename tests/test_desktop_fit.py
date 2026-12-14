"""The desktop of the old system on a new one: taskbar, menu button, menu entries, computer identity."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import ClassVar

from conftest import write_stubs
from distrohopper.core.model import Default
from distrohopper.modules import checks, plasma, secure
from distrohopper.modules.checks import ChecksModule, distrobox_container

LAYOUT = r"""[Containments][2]
plugin=org.kde.panel

[Containments][2][Applets][3]
plugin=org.kde.plasma.kickoff

[Containments][2][Applets][3][Configuration][General]
favoritesPortedToKAstats=true
icon=distributor-logo-steamdeck

[Containments][2][Applets][4]
plugin=org.kde.plasma.digitalclock

[Containments][2][Applets][4][Configuration][General]
icon=clock-of-the-old-theme

[Containments][2][Applets][5]
plugin=org.kde.plasma.icontasks

[Containments][2][Applets][5][Configuration][General]
launchers=preferred://filemanager,applications:io.github.kolunmi.Bazaar.desktop,applications:org.gnome.Ptyxis.desktop,file:///var/lib/flatpak/exports/share/applications/com.discordapp.Discord.desktop,preferred://browser,applications:steam.desktop,applications:org.gnome.Settings.desktop,[abc\,def]\napplications:org.kde.kate.desktop
"""


def _entry(folder: Path, name: str, exec_line: str = "true") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    f = folder / name
    f.write_text(f"[Desktop Entry]\nType=Application\nName={name}\nExec={exec_line}\n")
    return f


def _new_system(tmp_path: Path, monkeypatch) -> tuple[Path, dict[str, str]]:
    """A home and data folders: Steam and Discord as Flatpaks, Kate as a package, Waydroid apps in the home."""
    home = tmp_path / "home"
    usr = tmp_path / "usr/share"
    system_flatpak = tmp_path / "flatpak/exports/share"
    monkeypatch.setattr(plasma, "FLATPAK_SYSTEM", system_flatpak)
    _entry(system_flatpak / "applications", "com.valvesoftware.Steam.desktop")
    _entry(home / ".local/share/flatpak/exports/share/applications", "com.discordapp.Discord.desktop")
    _entry(usr / "applications", "org.kde.kate.desktop")
    _entry(home / ".local/share/applications", "waydroid.com.android.settings.desktop")
    icon = usr / "icons/breeze/places/22/start-here-kde.svg"
    icon.parent.mkdir(parents=True)
    icon.write_text("<svg/>")
    (home / ".config").mkdir(parents=True)
    (home / plasma.APPLETSRC).write_text(LAYOUT)
    return home, {"XDG_DATA_DIRS": str(usr)}


def _value(home: Path, key: str, group: str) -> str | None:
    inside = False
    for line in (home / plasma.APPLETSRC).read_text().splitlines():
        if line.startswith("["):
            inside = line == group
        elif inside and line.startswith(f"{key}="):
            return line.split("=", 1)[1]
    return None


def test_taskbar_keeps_the_apps_that_are_here_in_any_form(tmp_path, monkeypatch):
    home, env = _new_system(tmp_path, monkeypatch)
    changes = plasma.fit_layout(home, env, [], {"org.kde.plasma.kickoff": "start-here-kde"})
    launchers = _value(home, "launchers", "[Containments][2][Applets][5][Configuration][General]")
    assert launchers is not None
    assert plasma._split_list(launchers) == [
        "preferred://filemanager",
        # The system Flatpak of the old computer is a user Flatpak here: found by its id.
        "applications:com.discordapp.Discord.desktop",
        "preferred://browser",
        # The package of the old system is the Flatpak here.
        "applications:com.valvesoftware.Steam.desktop",
        r"[abc\,def]\napplications:org.kde.kate.desktop",
    ]
    # Not here, and GNOME Settings must not become the Android settings of Waydroid.
    assert changes.dropped == ["Bazaar", "Ptyxis", "Settings"]
    assert changes.kept == 5


def test_menu_button_gets_the_icon_of_this_system(tmp_path, monkeypatch):
    home, env = _new_system(tmp_path, monkeypatch)
    here = plasma.icons_in_layout(home)
    assert here == {
        "org.kde.plasma.kickoff": "distributor-logo-steamdeck",
        "org.kde.plasma.digitalclock": "clock-of-the-old-theme",
    }
    changes = plasma.fit_layout(home, env, [], {"org.kde.plasma.kickoff": "start-here-kde"})
    assert _value(home, "icon", "[Containments][2][Applets][3][Configuration][General]") == "start-here-kde"
    # No icon of this system to use: the line goes and the applet shows its own.
    assert _value(home, "icon", "[Containments][2][Applets][4][Configuration][General]") is None
    assert ("org.kde.plasma.kickoff", "distributor-logo-steamdeck", "start-here-kde") in changes.icons
    assert _value(home, "favoritesPortedToKAstats", "[Containments][2][Applets][3][Configuration][General]") == "true"


def test_layout_already_right_is_not_rewritten(tmp_path, monkeypatch):
    home, env = _new_system(tmp_path, monkeypatch)
    plasma.fit_layout(home, env, [], {"org.kde.plasma.kickoff": "start-here-kde"})
    before = (home / plasma.APPLETSRC).read_text()
    changes = plasma.fit_layout(home, env, [], {})
    assert not changes.any() and (home / plasma.APPLETSRC).read_text() == before


def test_launcher_file_in_the_old_home_follows_the_new_home(tmp_path, monkeypatch):
    home, _env = _new_system(tmp_path, monkeypatch)
    script = home / "Scripts/backup.sh"
    script.parent.mkdir()
    script.write_text("#!/bin/sh\n")
    url, _name = plasma.map_launcher("file:///var/home/bob/Scripts/backup.sh", {}, ["/var/home/bob"], str(home))
    assert url == f"file://{script}"
    assert plasma.map_launcher("file:///var/home/bob/Gone.sh", {}, ["/var/home/bob"], str(home))[0] == ""


def test_equivalent_ids_go_both_ways_and_only_when_unique():
    ids = ["org.mozilla.firefox.desktop", "code.desktop", "org.kde.settings.desktop", "org.gnome.Settings.desktop"]
    assert plasma.equivalent("firefox.desktop", ids) == "org.mozilla.firefox.desktop"
    assert plasma.equivalent("com.visualstudio.code.desktop", ids) == "code.desktop"
    assert plasma.equivalent("settings.desktop", ids) == ""  # two candidates: no guess
    assert plasma.equivalent("org.example.Settings.desktop", ids) == ""


def test_distrobox_entries_name_their_container():
    assert distrobox_container("distrobox", ["enter", "-n", "davincibox", "--", "/usr/bin/run-davinci"]) == "davincibox"
    assert distrobox_container("/usr/bin/distrobox-enter", ["-n", "Develop", "--", "windsurf", "%F"]) == "Develop"
    assert distrobox_container("/usr/bin/distrobox", ["enter", "ubuntu"]) == "ubuntu"
    assert distrobox_container("distrobox", ["enter", "--name=arch"]) == "arch"
    assert distrobox_container("distrobox", ["enter", "--root", "-n", "x"]) is None
    assert distrobox_container("distrobox", ["enter"]) == "my-distrobox"
    assert distrobox_container("steam", ["steam://rungameid/1"]) == ""


def test_menu_entries_of_what_did_not_come_are_moved(tmp_path, make_context, monkeypatch):
    home = tmp_path / "home"
    apps = home / ".local/share/applications"
    stubs = tmp_path / "stubs"
    write_stubs(
        stubs,
        {
            "podman": "#!/bin/sh\nprintf 'ubuntu\\tquay.io/toolbx/ubuntu-toolbox:24.04\\n'\n",
            "distrobox-enter": "#!/bin/sh\n",
            "steam": "#!/bin/sh\n",
        },
    )
    monkeypatch.setattr(checks, "WAYDROID_DATA", tmp_path / "no-waydroid")
    _entry(
        apps,
        "DaVinciResolve.desktop",
        "distrobox enter -n davincibox -- /usr/bin/run-davinci /opt/resolve/bin/resolve %u",
    )
    _entry(apps, "ubuntu-com.anthropic.Claude.desktop", "/usr/bin/distrobox-enter  -n ubuntu  --   claude-desktop  %U")
    _entry(apps, "Far Far West.desktop", "steam steam://rungameid/3124540")
    _entry(apps, "MOUSE P.I. For Hire.desktop", "steam steam://rungameid/2416450")
    _entry(apps, "My shortcut.desktop", "steam steam://rungameid/12345678901234567890")
    _entry(apps, "waydroid.org.lineageos.jelly.desktop", "waydroid app launch org.lineageos.jelly")
    _entry(apps / "wine/Programs", "Notepad++.desktop", 'env WINEPREFIX="/home/bob/.wine" wine C:\\\\npp.exe')
    appimage = home / "AppImages/eden.appimage"
    appimage.parent.mkdir(parents=True)
    appimage.write_text("")
    appimage.chmod(0o755)
    _entry(apps, "eden.desktop", f"env DESKTOPINTEGRATION=1 {appimage} %f")
    library = home / ".local/share/Steam/steamapps"
    library.mkdir(parents=True)
    (library / "appmanifest_2416450.acf").write_text('"AppState" {}')
    (home / ".config").mkdir(parents=True)
    (home / plasma.APPLETSRC).write_text(
        "[Containments][2][Applets][5]\nplugin=org.kde.plasma.icontasks\n\n"
        "[Containments][2][Applets][5][Configuration][General]\n"
        "launchers=applications:DaVinciResolve.desktop,applications:ubuntu-com.anthropic.Claude.desktop\n"
    )
    ctx = make_context(home)
    ctx.runner.env["PATH"] = str(stubs)
    ctx.runner.forget()
    ChecksModule()._entries(ctx)
    left = sorted(str(p.relative_to(apps)) for p in apps.rglob("*.desktop"))
    assert left == [
        "MOUSE P.I. For Hire.desktop",
        "My shortcut.desktop",
        "eden.desktop",
        "ubuntu-com.anthropic.Claude.desktop",
    ]
    moved = ctx.backup_dir / "disabled-entries/.local/share/applications"
    assert (moved / "DaVinciResolve.desktop").is_file() and (moved / "wine/Programs/Notepad++.desktop").is_file()
    # distrobox-enter is not in /usr/bin here: the entry is adapted to the command found on this system.
    assert "Exec=distrobox-enter  -n ubuntu" in (apps / "ubuntu-com.anthropic.Claude.desktop").read_text()
    launchers = (home / plasma.APPLETSRC).read_text()
    assert "launchers=applications:ubuntu-com.anthropic.Claude.desktop\n" in launchers


def test_identity_of_another_computer_is_offered_unchecked(tmp_path, make_context, monkeypatch):
    net = tmp_path / "net"
    for name, mac, kind in (("eno1", "08:8a:f1:a3:30:7a", "0"), ("wlan0", "2a:00:00:00:00:01", "3"), ("lo", "0", "0")):
        (net / name).mkdir(parents=True)
        (net / name / "address").write_text(mac + "\n")
        (net / name / "addr_assign_type").write_text(kind + "\n")
        if name != "lo":
            (net / name / "device").mkdir()
    ids = secure.hardware_ids(net)
    assert ids == [hashlib.sha256(b"08:8a:f1:a3:30:7a").hexdigest()[:16]]  # not the random Wi-Fi address
    assert secure.same_computer({"machine": "other", "hardware": ids}, net=net)
    assert not secure.same_computer({"machine": "other", "hardware": ["0123"]}, net=net)
    assert secure.same_computer({"machine": "other", "bluetooth_adapter": "aa:bb"}, "AA:BB", net=net)

    monkeypatch.setattr(secure, "hardware_ids", lambda net=None: [])
    home = tmp_path / "home"
    home.mkdir()
    ctx = make_context(home)

    class Copy:
        manifest: ClassVar[dict] = {"secure": {"system": {"encrypted": False}}}

        def categories(self):
            items = [{"id": i, "label": i} for i in ("wifi", "sshhost", "tailscale")]
            return {"network": {"items": items, "machine": "another-installation", "hardware": ["0123"]}}

    section = secure.SystemDataModule().restore_inventory(ctx, Copy())
    defaults = {i.id: i.default for i in section.items}
    assert defaults == {"wifi": Default.ON, "sshhost": Default.OFF, "tailscale": Default.OFF}
    assert "MagicDNS" in section.item("tailscale").note


def test_new_system_can_keep_its_own_look(tmp_path):
    from distrohopper.modules import look

    home = tmp_path / "home"
    (home / ".config").mkdir(parents=True)
    kdeglobals = home / ".config/kdeglobals"
    kdeglobals.write_text(
        "[General]\nColorScheme=BreezeLight\n\n[Icons]\nTheme=breeze\n\n[Colors:View]\nBackgroundNormal=255,255,255\n"
    )
    saved = look.snapshot(home)
    # The restore brings the settings of the old system.
    kdeglobals.write_text(
        "[General]\nColorScheme=BreezeDark\nTerminalApplication=kitty\n\n[Colors:View]\nBackgroundNormal=21,28,35\n\n"
        "[Colors:Window]\nBackgroundNormal=36,39,44\n\n[Icons]\nTheme=Papirus-Dark\n\n[KDE]\nSingleClick=false\n"
        "widgetStyle=kvantum\n"
    )
    (home / ".config/kcminputrc").write_text("[Mouse]\ncursorTheme=Bibata\nXLbInptNaturalScroll=true\n")
    assert look.put_back(home, saved) == [".config/kcminputrc", ".config/kdeglobals"]
    text = kdeglobals.read_text()
    assert "ColorScheme=BreezeLight" in text and "Theme=breeze\n" in text and "255,255,255" in text
    assert "BreezeDark" not in text and "Papirus" not in text and "Colors:Window" not in text
    assert "widgetStyle" not in text  # this system had none: its default comes back
    assert "TerminalApplication=kitty" in text and "SingleClick=false" in text  # the other settings stay
    assert (home / ".config/kcminputrc").read_text() == "[Mouse]\nXLbInptNaturalScroll=true\n"
    assert look.put_back(home, saved) == []


def test_gnome_keeps_its_theme_in_dconf():
    from distrohopper.modules.look import without_dconf_look

    text = "[org/gnome/desktop/interface]\ncolor-scheme='prefer-dark'\nfont-name='Noto Sans 10'\nicon-theme='Papirus'\n"
    assert without_dconf_look(text) == "[org/gnome/desktop/interface]\nfont-name='Noto Sans 10'\n"


def test_look_is_a_choice_of_the_settings_section(tmp_path, make_context):
    from distrohopper.modules.homedata import ConfigModule
    from distrohopper.modules.look import LOOK_PATHS

    home = tmp_path / "home"
    home.mkdir()
    ctx = make_context(home)

    class Copy:
        manifest: ClassVar[dict] = {"source": {}}

        def categories(self):
            return {"config": {"roots": [".config", ".local"], "items": []}}

        def has_tree(self, category):
            return category == "config"

        def roots(self, category):
            return [".config", ".local"]

        def missing_roots(self, category, roots):
            return set()

    ctx.copy = Copy()
    module = ConfigModule()
    section = module.restore_inventory(ctx, ctx.copy)
    assert [i.id for i in section.items] == ["_base", "_look"] and section.item("_look").default == Default.ON
    assert module.restore_roots(ctx, ["_base", "_look"], ctx.copy) == [".config", ".local"]
    assert module.restore_item_excludes(ctx, ["_base", "_look"], ctx.copy) == []
    assert module.restore_item_excludes(ctx, ["_base"], ctx.copy) == [f"/{p}" for p in LOOK_PATHS]
