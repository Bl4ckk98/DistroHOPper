"""Restore decisions that do not need a real copy: package translation and shell merging."""

from __future__ import annotations

import json
from pathlib import Path

from conftest import write_stubs
from distrohopper.core.model import Default, Inventory, Plan
from distrohopper.modules.apps import ProgramsModule
from distrohopper.modules.homedata import ConfigModule
from distrohopper.modules.shell import ShellModule, added_lines, drop_missing_sources


class FakeCopy:
    backend = "mirror"

    def __init__(self, lists: Path, manifest: dict, files: dict[str, str] | None = None):
        self.lists = lists
        self.manifest = manifest
        self.files = files or {}
        self.target = None

    def categories(self):
        return self.manifest.get("categories", {})

    def has_tree(self, cat):
        return cat in self.categories()

    def roots(self, cat):
        return self.categories().get(cat, {}).get("roots", [])

    def missing_roots(self, cat, roots):
        return set()

    def encrypted_parts(self):
        return []

    def get_file(self, category, relpath, dest):
        if relpath not in self.files:
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(self.files[relpath])
        return True


def test_fedora_packages_are_offered_on_arch(tmp_path, make_context):
    write_stubs(
        tmp_path / "stubs",
        {
            "pacman": "#!/bin/sh\ncase \"$1\" in\n -Slq) printf 'go\\nhtop\\nvim\\nnetworkmanager-openvpn\\n' ;;\n"
            " -Qq) printf 'vim\\n' ;;\n *) exit 1 ;;\nesac\n",
        },
    )
    lists = tmp_path / "lists"
    lists.mkdir()
    (lists / "packages.json").write_text(
        json.dumps(
            {
                "manager": "dnf",
                "family": "fedora",
                "user_installed": ["golang", "htop", "vim-enhanced", "fedora-only-thing"],
            }
        )
    )
    (lists / "tools.json").write_text("[]")
    home = tmp_path / "home"
    home.mkdir()
    ctx = make_context(home, distro_id="arch")
    ctx.system.package_manager, ctx.system.family = "pacman", "arch"
    # Only the stubs: a program whose command is found here (htop on the CI runner) is not offered again.
    ctx.runner.env["PATH"] = str(tmp_path / "stubs")
    ctx.runner.forget()
    copy = FakeCopy(
        lists,
        {"source": {"family": "fedora", "distro_id": "fedora"}, "categories": {"network": {"vpn_types": ["openvpn"]}}},
    )
    ctx.copy = copy
    section = ProgramsModule().restore_inventory(ctx, copy)
    ids = {i.id: i for i in section.items}
    assert "go" in ids and "htop" in ids and "networkmanager-openvpn" in ids
    assert "vim" not in ids  # vim-enhanced is vim on Arch, and it is installed already
    info = ids["info:missing"]
    assert info.default == Default.INFO and "fedora-only-thing" in info.note


def test_added_lines_and_missing_sources():
    base = "# default\n[ -f /etc/bashrc ] && . /etc/bashrc\nexport PATH\n"
    mine = "# default\n[ -f /etc/bashrc ] && . /etc/bashrc\nexport PATH\nalias gs='git status'\n. /etc/only-on-fedora\n"
    assert added_lines(base, mine) == ["alias gs='git status'", ". /etc/only-on-fedora"]
    assert drop_missing_sources([". /etc/only-on-fedora", "alias x=y"]) == ["alias x=y"]


def _cross_distro_bashrc(tmp_path, make_context, distro_id="arch"):
    """A Fedora copy with your .bashrc and fish settings, restored on another system with its own files."""
    home = tmp_path / "home"
    (home / ".config/fish").mkdir(parents=True)
    (home / ".bashrc").write_text("# Arch default bashrc\nPS1='[\\u@\\h \\W]\\$ '\n")
    (home / ".config/fish/config.fish").write_text("# fish default\n")
    (home / ".zshrc").write_text("# same on both\n")
    lists = tmp_path / "lists"
    (lists / "skel").mkdir(parents=True)
    (lists / "skel/.bashrc").write_text("# Fedora default\n")
    old = "# Fedora default\nalias gs='git status'\nexport EDITOR=vim\n"
    ctx = make_context(home, distro_id=distro_id)
    copy = FakeCopy(
        lists,
        {
            "source": {"distro_id": "fedora", "distro_name": "Fedora 43", "login_shell": "/bin/bash"},
            "categories": {"config": {"roots": [".config", ".local", ".bashrc", ".zshrc", ".gitconfig"]}},
        },
        {".bashrc": old, ".config/fish/config.fish": "set -gx EDITOR vim\n", ".zshrc": "# same on both\n"},
    )
    ctx.copy = copy
    return ctx, copy, home, old


def test_shell_files_are_offered_in_one_place(tmp_path, make_context):
    ctx, copy, _home, _old = _cross_distro_bashrc(tmp_path, make_context)
    shell = ShellModule().restore_inventory(ctx, copy)
    config = ConfigModule().restore_inventory(ctx, copy)
    inv = Inventory("restore", sections=[config, shell])
    # Each file that can be merged appears only in "Terminal and shell": merged, or the old one as it was.
    assert {i.id for i in config.items} == {"_base", "_look", ".zshrc", ".gitconfig"}
    merge, old = shell.item("merge:.bashrc"), shell.item("old:.bashrc")
    assert merge.default == Default.ON and old.default == Default.OFF
    assert merge.alternative == ("shell", "old:.bashrc") and old.alternative == ("shell", "merge:.bashrc")
    assert shell.item("merge:.config/fish/config.fish") is not None
    assert shell.item("merge:.zshrc") is None  # the same file on both systems: nothing to choose
    plan = Plan.from_inventory(inv)
    assert plan.has("shell", "merge:.bashrc") and not plan.has("shell", "old:.bashrc")
    plan.select("shell", "old:.bashrc")
    plan.settle(inv, prefer={"shell/old:.bashrc"})
    assert plan.has("shell", "old:.bashrc") and not plan.has("shell", "merge:.bashrc")
    # The settings section does not copy them, not even config.fish inside ~/.config.
    excludes = ConfigModule().restore_excludes(ctx)
    assert "/.bashrc" in excludes and "/.config/fish/config.fish" in excludes and "/.zshrc" not in excludes


def test_shell_files_stay_with_the_settings_on_the_same_distribution(tmp_path, make_context):
    ctx, copy, _home, _old = _cross_distro_bashrc(tmp_path, make_context, distro_id="fedora")
    assert ShellModule().restore_inventory(ctx, copy) is None
    config = ConfigModule().restore_inventory(ctx, copy)
    assert ".bashrc" in {i.id for i in config.items}
    assert "/.bashrc" not in ConfigModule().restore_excludes(ctx)


def test_bashrc_is_merged_on_another_distribution(tmp_path, make_context):
    ctx, copy, home, _old = _cross_distro_bashrc(tmp_path, make_context)
    module = ShellModule()
    item = module.restore_inventory(ctx, copy).item("merge:.bashrc")
    assert item is not None and "2" in item.label
    ctx.state["plan"] = Plan("restore", selected={"shell": ["merge:.bashrc"]})
    module.restore_run(ctx, ["merge:.bashrc"], copy)
    merged = (home / ".bashrc").read_text()
    assert merged.startswith("# Arch default bashrc")
    assert "alias gs='git status'" in merged and "export EDITOR=vim" in merged
    assert merged.count("# >>> DistroHOPper >>>") == 1
    assert (ctx.backup_dir / ".bashrc").read_text().startswith("# Arch default bashrc")


def test_bashrc_of_the_old_system_as_it_was(tmp_path, make_context):
    ctx, copy, home, old = _cross_distro_bashrc(tmp_path, make_context)
    ctx.state["plan"] = Plan("restore", selected={"shell": ["old:.bashrc"]})
    ShellModule().restore_run(ctx, ["old:.bashrc"], copy)
    assert (home / ".bashrc").read_text() == old
    assert (ctx.backup_dir / ".bashrc").read_text().startswith("# Arch default bashrc")
    assert (home / ".config/fish/config.fish").read_text() == "# fish default\n"  # not chosen: untouched


def test_bashrc_of_this_system_stays_when_neither_is_chosen(tmp_path, make_context):
    ctx, copy, home, _old = _cross_distro_bashrc(tmp_path, make_context)
    before = (home / ".bashrc").read_text()
    ctx.state["plan"] = Plan("restore", selected={"shell": []})
    ShellModule().restore_run(ctx, [], copy)
    assert (home / ".bashrc").read_text() == before
    assert not (ctx.backup_dir / ".bashrc").exists()
