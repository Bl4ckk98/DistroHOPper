"""Terminal tools between distributions: system package or Homebrew, image-based systems, kernel parameters."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from distrohopper.core.model import ALT, Default, Inventory, Item, Plan, Section
from distrohopper.modules.apps import BrewModule, ProgramsModule
from distrohopper.modules.system import kernel_args_hint
from distrohopper.privileged import ops
from distrohopper.system.packages import PackageManager, install_commands
from test_restore_logic import FakeCopy


def _only(folder: Path, *commands: str) -> str:
    """A PATH holding just these (fake) commands."""
    folder.mkdir(parents=True, exist_ok=True)
    for name in commands:
        p = folder / name
        p.write_text("#!/bin/sh\nexit 1\n")
        p.chmod(p.stat().st_mode | stat.S_IXUSR)
    return str(folder)


@pytest.fixture
def restore(tmp_path, make_context, monkeypatch):
    """restore(packages, tools, brewfile, manager, atomic, layering, available, commands) -> (ctx, copy)."""

    def factory(
        user_installed=(),
        tools=(),
        brewfile="",
        manager="dnf",
        atomic=False,
        layering=True,
        available=None,
        commands=("brew",),
    ):
        lists = tmp_path / "lists"
        lists.mkdir(exist_ok=True)
        (lists / "packages.json").write_text(
            json.dumps({"manager": "dnf", "family": "fedora", "user_installed": list(user_installed)})
        )
        (lists / "tools.json").write_text(json.dumps(list(tools)))
        if brewfile:
            (lists / "Brewfile").write_text(brewfile)
        home = tmp_path / "home"
        home.mkdir(exist_ok=True)
        ctx = make_context(home)
        ctx.system.package_manager, ctx.system.atomic, ctx.system.layering = manager, atomic, layering
        ctx.runner.env["PATH"] = _only(tmp_path / "path", *commands)
        ctx.runner.forget()
        names = set(available if available is not None else user_installed)
        monkeypatch.setattr(PackageManager, "installed", lambda self: set())
        monkeypatch.setattr(PackageManager, "available", lambda self: names)
        monkeypatch.setattr(PackageManager, "provides", lambda self, wanted: set())
        copy = FakeCopy(lists, {"source": {"family": "fedora", "distro_id": "fedora"}, "categories": {}})
        copy.target = type("Target", (), {"remote": False})()
        ctx.copy = copy
        return ctx, copy

    return factory


def _inventory(ctx, copy) -> Inventory:
    inv = Inventory("restore")
    for module in (ProgramsModule(), BrewModule()):
        section = module.restore_inventory(ctx, copy)
        if section is not None:
            inv.sections.append(section)
    return inv


def test_a_tool_installed_with_homebrew_is_offered_once_with_a_choice(restore):
    # fastfetch came from Homebrew: the command was found (tools.json) and it is in the Brewfile.
    ctx, copy = restore(tools=["fastfetch"], brewfile='brew "fastfetch"\n', available={"fastfetch"})
    inv = _inventory(ctx, copy)
    system = inv.item("programs", "fastfetch")
    brew = inv.item("brew", "brew:fastfetch")
    assert system.alternative == ("brew", "brew:fastfetch") and brew.alternative == ("programs", "fastfetch")
    assert system.default == Default.OFF and brew.default == Default.ON  # as on the old system
    plan = Plan.from_inventory(inv)
    assert plan.has("brew", "brew:fastfetch") and not plan.has("programs", "fastfetch")


def test_a_package_installed_both_ways_keeps_the_system_one_on_a_normal_system(restore):
    ctx, copy = restore(user_installed=["htop"], brewfile='brew "htop"\n')
    inv = _inventory(ctx, copy)
    assert inv.item("programs", "htop").default == Default.ON
    assert inv.item("brew", "brew:htop").default == Default.OFF
    plan = Plan.from_inventory(inv)
    assert plan.has("programs", "htop") and not plan.has("brew", "brew:htop")


def test_without_homebrew_on_the_old_system_nothing_changes_on_a_normal_system(restore):
    ctx, copy = restore(user_installed=["htop", "vim-enhanced"])
    inv = _inventory(ctx, copy)
    assert inv.item("programs", "htop").alternative is None
    assert inv.section("brew") is None


def test_image_based_system_offers_terminal_tools_with_homebrew(restore):
    ctx, copy = restore(
        user_installed=["btop", "fd-find", "vim-enhanced"], tools=["starship"], manager="rpm-ostree", atomic=True
    )
    inv = _inventory(ctx, copy)
    btop = inv.item("programs", "btop")
    assert btop.default == Default.OFF and btop.alternative == ("brew", "brew:btop")
    assert inv.item("brew", "brew:btop").default == Default.ON
    assert inv.item("brew", "brew:fd").alternative == ("programs", "fd-find")  # package fd-find, formula fd
    assert inv.item("programs", "vim-enhanced").alternative is None  # not a tool meant for Homebrew
    # starship has no Fedora package: Homebrew is the only way, and it is not listed as missing.
    starship = inv.item("brew", "brew:starship")
    assert starship.default == Default.ON and starship.alternative is None
    missing = inv.item("programs", "info:missing")
    assert missing is None or "starship" not in missing.note
    plan = Plan.from_inventory(inv)
    assert plan.has("brew", "brew:btop") and not plan.has("programs", "btop")


def test_a_read_only_image_accepts_no_package(restore):
    # SteamOS: pacman exists, but the system cannot take packages.
    ctx, copy = restore(user_installed=["btop", "vim-enhanced"], manager="pacman", atomic=True, layering=False)
    inv = _inventory(ctx, copy)
    programs = inv.section("programs")
    assert all(i.default == Default.INFO for i in programs.items)
    assert programs.item("btop") is None and programs.item("info:btop") is None  # Homebrew takes it
    assert "Homebrew" in programs.item("info:vim-enhanced").note
    assert inv.item("brew", "brew:btop").default == Default.ON
    ProgramsModule().restore_run(ctx, [], copy)  # nothing selectable, nothing to install
    ctx.state["plan"] = Plan("restore", selected={"flatpakapps": ["x"]})
    ProgramsModule().restore_run(ctx, [], copy)  # flatpak is needed but cannot be installed
    assert any("flatpak" in m.text for m in ctx.events.report.manual)


def test_homebrew_does_not_offer_a_second_copy_of_what_the_system_has(restore):
    ctx, copy = restore(brewfile='brew "fastfetch"\nbrew "jq"\n', commands=("brew", "fastfetch"))
    inv = _inventory(ctx, copy)
    assert inv.item("brew", "brew:fastfetch").default == Default.OFF
    assert inv.item("brew", "brew:jq").default == Default.ON


def test_settle_keeps_the_preferred_or_the_recommended_item():
    a = Item("fastfetch", "fastfetch", default=Default.OFF, data={ALT: "brew/brew:fastfetch"})
    b = Item("brew:fastfetch", "fastfetch", default=Default.ON, data={ALT: "programs/fastfetch"})
    inv = Inventory("restore", sections=[Section("programs", "P", "", items=[a]), Section("brew", "B", "", items=[b])])
    plan = Plan("restore", selected={"programs": ["fastfetch"], "brew": ["brew:fastfetch"]})
    plan.settle(inv)
    assert plan.items("programs") == [] and plan.items("brew") == ["brew:fastfetch"]
    plan = Plan("restore", selected={"programs": ["fastfetch"], "brew": ["brew:fastfetch"]})
    plan.settle(inv, prefer={"programs/fastfetch"})
    assert plan.items("programs") == ["fastfetch"] and plan.items("brew") == []


def test_rpm_ostree_installs_what_it_can_when_one_package_is_missing(tmp_path):
    calls = []

    def run(args, env=None, check=False, timeout=None):
        calls.append(args)
        return 1 if "nonexistent" in args else 0

    ctx = ops.Context(os.getuid(), lambda _line: None, tmp_path, test=True)
    ctx.run = run
    names = ["btop", "htop", "nonexistent", "tmux", "jq"]
    res = ops.op_packages_install(ctx, {"manager": "rpm-ostree", "names": names})
    assert res == {"installed": ["btop", "htop", "tmux", "jq"], "failed": ["nonexistent"]}
    real = [c for c in calls if "--dry-run" not in c]
    assert len(real) == 2 and real[-1][-4:] == ["btop", "htop", "tmux", "jq"]  # one deployment for the good ones
    assert all(c[:3] == ["rpm-ostree", "install", "--dry-run"] for c in calls if c not in real)


def test_transactional_update_builds_on_the_previous_snapshot():
    cmds = install_commands("zypper", ["htop"], {"transactional-update": "/usr/sbin/transactional-update"})
    assert cmds[0][0][:3] == ["transactional-update", "--non-interactive", "--continue"]


def test_kernel_parameters_come_with_the_command_of_this_system(make_context, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    ctx = make_context(home)
    ctx.system.package_manager = "rpm-ostree"
    assert "sudo rpm-ostree kargs --append=nvidia-drm.modeset=1 --append=quiet" in kernel_args_hint(
        ctx, ["nvidia-drm.modeset=1", "quiet"]
    )
    ctx.system.package_manager = "pacman"
    ctx.runner.env["PATH"] = _only(tmp_path / "empty")
    ctx.runner.forget()
    assert "sudo" not in kernel_args_hint(ctx, ["quiet"])
