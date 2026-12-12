"""Restore decisions that do not need a real copy: package translation and shell merging."""

from __future__ import annotations

import json
from pathlib import Path

from conftest import write_stubs
from distrohopper.core.model import Default, Plan
from distrohopper.modules.apps import ProgramsModule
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


def test_bashrc_is_merged_on_another_distribution(tmp_path, make_context):
    home = tmp_path / "home"
    home.mkdir()
    (home / ".bashrc").write_text("# Arch default bashrc\nPS1='[\\u@\\h \\W]\\$ '\n")
    lists = tmp_path / "lists"
    (lists / "skel").mkdir(parents=True)
    (lists / "skel/.bashrc").write_text("# Fedora default\n")
    old = "# Fedora default\nalias gs='git status'\nexport EDITOR=vim\n"
    ctx = make_context(home, distro_id="arch")
    copy = FakeCopy(
        lists,
        {
            "source": {"distro_id": "fedora", "distro_name": "Fedora 43", "login_shell": "/bin/bash"},
            "categories": {"config": {"roots": [".config", ".bashrc"]}},
        },
        {".bashrc": old},
    )
    ctx.copy = copy
    module = ShellModule()
    section = module.restore_inventory(ctx, copy)
    item = section.item("merge:.bashrc")
    assert item is not None and "2" in item.label
    # The config restore put the old file in place and kept the new one aside: the shell module merges them.
    ctx.backup_dir.mkdir(parents=True)
    (ctx.backup_dir / ".bashrc").write_text((home / ".bashrc").read_text())
    (home / ".bashrc").write_text(old)
    ctx.state["plan"] = Plan("restore", selected={"shell": ["merge:.bashrc"]})
    module.restore_run(ctx, ["merge:.bashrc"], copy)
    merged = (home / ".bashrc").read_text()
    assert merged.startswith("# Arch default bashrc")
    assert "alias gs='git status'" in merged and "export EDITOR=vim" in merged
    assert merged.count("# >>> DistroHOPper >>>") == 1
