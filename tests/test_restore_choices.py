"""What the restore offers: only what the copy chose, not what is here already, in words for people."""

from __future__ import annotations

import shutil
import subprocess
from types import SimpleNamespace

import pytest

from distrohopper.core.model import Inventory, Item, Plan, Section
from distrohopper.modules.apps import flatpak_names, native_app
from distrohopper.modules.lists import chosen_containers, keep_chosen_brew
from distrohopper.modules.shell import bash_to_fish

BASHRC = """\
alias ll='ls -la'
alias old=`date`
export EDITOR=nvim
export PATH="$HOME/.local/bin:$PATH"
PATH=$PATH:/opt/tools/bin
export GOPATH="${HOME}/go"
HISTSIZE=10000
shopt -s histappend
eval "$(starship init bash)"
command -v zoxide >/dev/null && eval "$(zoxide init bash --cmd cd)"
eval "$(fzf --bash)"
mkcd() { mkdir -p "$1" && cd "$1"; }
say() { echo "ciao $@"; }
source ~/.cargo/env
if [ -f ~/.secrets ]; then
    . ~/.secrets
fi
eval "$(ssh-agent -s)"
"""


def test_bashrc_becomes_fish():
    out, manual = bash_to_fish(BASHRC.splitlines())
    assert out == [
        "alias ll='ls -la'",
        "set -gx EDITOR nvim",
        "fish_add_path --global --path $HOME/.local/bin",
        "fish_add_path --global --path --append /opt/tools/bin",
        'set -gx GOPATH "{$HOME}/go"',
        "type -q starship; and starship init fish | source",
        "type -q zoxide; and zoxide init fish --cmd cd | source",
        "type -q fzf; and fzf --fish | source",
        "function mkcd; mkdir -p $argv[1] && cd $argv[1]; end",
        'function say; echo "ciao $argv"; end',
        "test -f ~/.cargo/env.fish; and source ~/.cargo/env.fish",
    ]
    # Backticks, a block, an agent started for bash: to rewrite by hand. History and options: dropped.
    assert manual == [
        "alias old=`date`",
        "if [ -f ~/.secrets ]; then",
        "    . ~/.secrets",
        "fi",
        'eval "$(ssh-agent -s)"',
    ]


@pytest.mark.skipif(not shutil.which("fish"), reason="needs fish")
def test_the_fish_lines_are_valid_fish(tmp_path):
    out, _manual = bash_to_fish(BASHRC.splitlines())
    script = tmp_path / "distrohopper.fish"
    script.write_text("\n".join(out) + "\n")
    assert subprocess.run(["fish", "-n", str(script)], capture_output=True).returncode == 0


def _ctx(plan: Plan, inventory: Inventory | None = None):
    return SimpleNamespace(state={"plan": plan, "export_inventory": inventory})


def test_only_chosen_containers_come_back():
    boxes = [{"name": "Fedora43", "image": "fedora:43"}, {"name": "ubuntu", "image": "ubuntu:24.04"}]
    plan = Plan("export")
    plan.select("containers", "dbx:Fedora43")
    plan.select("containers", "dbx:ubuntu", False)
    assert [b["name"] for b in chosen_containers(_ctx(plan), boxes)] == ["Fedora43"]
    assert chosen_containers(_ctx(Plan("export")), boxes) == []  # the section was left out
    assert chosen_containers(SimpleNamespace(state={}), boxes) == boxes  # no choice made: as before


def test_only_chosen_homebrew_packages_are_kept(tmp_path):
    brewfile = tmp_path / "Brewfile"
    brewfile.write_text('tap "user/tools"\nbrew "btop"\nbrew "user/tools/thing"\nbrew "libdep"\ncask "font-x"\n')
    section = Section(
        "brew", "Homebrew", "", items=[Item(i, i) for i in ("brew:btop", "brew:user/tools/thing", "cask:font-x")]
    )
    plan = Plan("export")
    plan.select("brew", "brew:btop")
    keep_chosen_brew(_ctx(plan, Inventory("export", sections=[section])), brewfile)
    # Not offered (libdep) stays: only what was offered and left out goes.
    assert brewfile.read_text() == 'tap "user/tools"\nbrew "btop"\nbrew "libdep"\n'


def test_apps_installed_another_way_are_recognised(tmp_path, monkeypatch, make_context):
    from distrohopper.modules import apps

    menu = tmp_path / "applications"
    menu.mkdir()
    (menu / "org.kde.filelight.desktop").write_text("[Desktop Entry]\n")
    monkeypatch.setattr(apps, "_APP_DIRS", (str(menu),))
    ctx = make_context(tmp_path / "home")
    assert native_app(ctx, "org.kde.filelight").endswith("org.kde.filelight.desktop")
    assert native_app(ctx, "org.example.Nothing") == ""
    assert flatpak_names(["org.kde.filelight", "com.visualstudio.code"]) == {"filelight", "code"}
