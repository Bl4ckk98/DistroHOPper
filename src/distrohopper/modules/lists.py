"""The lists: what was installed and configured on this system.

Saved at every copy, always: the restore reads them to offer programs,
services, groups, disks and settings. They are small text and JSON files in
lists/, readable without this program.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import urllib.parse
from pathlib import Path
from typing import Any

from distrohopper.core.files import write_json
from distrohopper.core.i18n import _
from distrohopper.core.runner import read_text
from distrohopper.engine.context import RunContext
from distrohopper.modules.containers import list_containers
from distrohopper.system import appimage, flatpak, services
from distrohopper.system.info import desktop_version


def _write(path: Path, text: str) -> None:
    if text.strip():
        path.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")


def shell_snapshot(ctx: RunContext) -> str:
    """Aliases and tools active in an interactive bash, also those set by the distribution."""
    script = (
        'printf "\\n@@BEGIN@@\\n"; alias -p; '
        '[ -n "${STARSHIP_SHELL:-}" ] && echo "@@S starship"; '
        '[ -n "${ATUIN_SESSION:-}" ] && echo "@@S atuin"; '
        'declare -F __zoxide_z >/dev/null && echo "@@S zoxide"; '
        'declare -F _direnv_hook >/dev/null && echo "@@S direnv"; '
        '{ declare -F __fzf_select__ || declare -F __fzf_history__; } >/dev/null && echo "@@S fzf"; true'
    )
    if not ctx.runner.which("bash"):
        return ""
    res = ctx.runner.query(["setsid", "bash", "-ic", script], timeout=20)
    return res.out.split("@@BEGIN@@\n", 1)[1] if "@@BEGIN@@\n" in res.out else ""


def personal_etc_files(ctx: RunContext) -> list[dict[str, Any]]:
    """Files in the usual /etc folders that no package owns (or, on image-based systems, that differ from the image)."""
    owned = None if ctx.system.atomic else ctx.pm.owned_files()
    image_etc = Path("/usr/etc")
    out = []
    for d in ctx.kb.system("etc_dirs") or []:
        base = Path(d)
        if not base.is_dir():
            continue
        try:
            if d in ("/etc/systemd/system", "/etc/systemd/user"):
                candidates = [
                    p
                    for p in base.rglob("*")
                    if p.is_file()
                    and len(p.relative_to(base).parts) <= 2
                    and (
                        p.suffix in (".service", ".timer", ".socket", ".mount", ".path", ".target")
                        or (p.parent.name.endswith(".d") and p.suffix == ".conf")
                    )
                ]
            else:
                candidates = [p for p in base.iterdir() if p.is_file()]
        except OSError:
            continue
        for f in sorted(candidates):
            rel = str(f)[len("/etc/") :]
            if ctx.system.atomic and image_etc.is_dir():
                twin = image_etc / rel
                if twin.exists():
                    try:
                        if twin.read_bytes() == f.read_bytes():
                            continue
                    except OSError:
                        pass
                    state = "modified"
                else:
                    state = "new"
            else:
                if owned is not None and str(f) in owned:
                    continue
                if owned is None and not ctx.system.atomic:
                    state = "unknown"
                else:
                    state = "new"
            out.append({"path": str(f), "state": state, "readable": os.access(f, os.R_OK)})
    out += _changed_single_files(ctx, owned, image_etc, {e["path"] for e in out})
    return out


def _changed_single_files(
    ctx: RunContext, owned: set[str] | None, image_etc: Path, seen: set[str]
) -> list[dict[str, Any]]:
    """Login screen and X11 files (etc_files): kept when the user created or changed them."""
    candidates = [f for f in ctx.kb.system("etc_files") or [] if f not in seen and Path(f).is_file()]
    out = []
    owned_ones = []
    for f in candidates:
        if ctx.system.atomic and image_etc.is_dir():
            twin = image_etc / f[len("/etc/") :]
            try:
                same = twin.is_file() and twin.read_bytes() == Path(f).read_bytes()
            except OSError:
                same = False
            if not same:
                out.append(
                    {"path": f, "state": "modified" if twin.exists() else "new", "readable": os.access(f, os.R_OK)}
                )
        elif owned is not None and f not in owned:
            out.append({"path": f, "state": "new", "readable": os.access(f, os.R_OK)})
        else:
            owned_ones.append(f)
    for f in sorted(ctx.pm.modified(owned_ones)) if owned_ones else []:
        out.append({"path": f, "state": "modified", "readable": os.access(f, os.R_OK)})
    return out


def _avatar(ctx: RunContext, folder: Path) -> str:
    """The picture of the user on the login screen (AccountsService), if readable."""
    icon = Path("/var/lib/AccountsService/icons") / ctx.system.user
    try:
        if icon.is_file() and 0 < icon.stat().st_size <= 2_000_000:
            shutil.copy2(icon, folder / "avatar")
            return "avatar"
    except OSError:
        pass
    return ""


def _wallpapers(ctx: RunContext) -> list[str]:
    home = ctx.home
    found: list[str] = []
    for f in (home / ".config/plasma-org.kde.plasma.desktop-appletsrc", home / ".config/kscreenlockerrc"):
        for line in read_text(f).splitlines():
            if line.startswith("Image="):
                found.append(line[6:])
    if ctx.runner.which("gsettings"):
        for schema, key in (
            ("org.gnome.desktop.background", "picture-uri"),
            ("org.gnome.desktop.background", "picture-uri-dark"),
            ("org.gnome.desktop.screensaver", "picture-uri"),
        ):
            found.append(ctx.runner.query(["gsettings", "get", schema, key], timeout=5).out.strip().strip("'"))
    out = []
    for v in found:
        v = urllib.parse.unquote(v.removeprefix("file://")).rstrip("/")
        if v and os.path.exists(v) and not v.startswith((str(home) + "/", ctx.system.home_real + "/")) and v not in out:
            out.append(v)
    return out


def _settings(ctx: RunContext) -> dict[str, str]:
    r = ctx.runner
    out = {"hostname": r.query(["hostnamectl", "hostname"], timeout=10).out.strip() or ctx.system.host}
    out["timezone"] = r.query(["timedatectl", "show", "-p", "Timezone", "--value"], timeout=10).out.strip()
    out["local_rtc"] = r.query(["timedatectl", "show", "-p", "LocalRTC", "--value"], timeout=10).out.strip()
    status = r.query(["localectl", "status"], timeout=10).out
    m = re.search(r"LANG=(\S+)", status)
    out["locale"] = m.group(1) if m else ""
    m = re.search(r"VC Keymap:\s*(\S+)", status)
    out["keymap"] = m.group(1) if m else ""
    for key, label in (
        ("x11_layout", "X11 Layout"),
        ("x11_model", "X11 Model"),
        ("x11_variant", "X11 Variant"),
        ("x11_options", "X11 Options"),
    ):
        m = re.search(rf"{label}:\s*(\S+)", status)
        out[key] = m.group(1) if m else ""
    return out


def data_disks_fstab(ctx: RunContext) -> list[str]:
    system_mount = ctx.kb.regex("fstab_system_mounts")
    out = []
    for line in read_text("/etc/fstab").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        f = s.split()
        if len(f) < 4 or f[2] == "swap" or f[1] in ("none", "swap") or system_mount.match(f[1]):
            continue
        out.append(s)
    return out


def chosen_containers(ctx: RunContext, boxes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The containers to create again on the new system: those chosen in this copy (all, without a choice)."""
    plan = ctx.state.get("plan")
    if plan is None:
        return boxes
    chosen = {i.split(":", 1)[1] for i in plan.items("containers") if i.startswith(("dbx:", "img:"))}
    return [b for b in boxes if b.get("name") in chosen]


def keep_chosen_brew(ctx: RunContext, brewfile: Path) -> None:
    """Leave out of the Brewfile the Homebrew packages that were offered for this copy and not chosen."""
    inv, plan = ctx.state.get("export_inventory"), ctx.state.get("plan")
    section = inv.section("brew") if inv is not None else None
    if section is None or plan is None or not brewfile.is_file():
        return
    offered, chosen = {i.id for i in section.items}, set(plan.items("brew"))
    lines = []
    for line in brewfile.read_text(encoding="utf-8").splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2 and parts[0] in ("brew", "cask"):
            name = parts[1].split(",")[0].strip().strip('"')
            item = f"{parts[0]}:{name}"
            if item in offered and item not in chosen:
                continue
        lines.append(line)
    brewfile.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_lists(ctx: RunContext, folder: Path) -> dict[str, Any]:
    """Fill ``folder`` with the lists. Returns a short summary for the log."""
    r, sysi = ctx.runner, ctx.system
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    summary: dict[str, Any] = {}

    system = sysi.to_dict()
    system["desktop_version"] = system.get("desktop_version") or desktop_version(r, sysi.desktop)
    gpu = r.query(["lspci"], timeout=10).out if r.which("lspci") else ""
    system["gpu"] = [line for line in gpu.splitlines() if re.search(r"VGA|3D|Display", line)]
    cpu = next(
        (
            line.split(":", 1)[1].strip()
            for line in read_text("/proc/cpuinfo").splitlines()
            if line.startswith("model name")
        ),
        "",
    )
    system["cpu"] = cpu
    write_json(folder / "system.json", system)

    pkgs = {
        "manager": sysi.package_manager,
        "family": sysi.family,
        "user_installed": ctx.pm.user_installed(),
        "foreign": ctx.pm.foreign(),
    }
    write_json(folder / "packages.json", pkgs)
    summary["packages"] = len(pkgs["user_installed"])

    if r.which("flatpak"):
        apps = [a.__dict__ for a in flatpak.apps(r)]
        write_json(
            folder / "flatpak.json",
            {"apps": apps, "remotes": flatpak.remotes(r), "runtimes": flatpak.pinned_runtimes(r)},
        )
        summary["flatpak"] = len(apps)
        user_ov = ctx.home / ".local/share/flatpak/overrides"
        if user_ov.is_dir():
            shutil.copytree(user_ov, folder / "flatpak-overrides-user", symlinks=True)
        if Path("/var/lib/flatpak/overrides").is_dir():
            shutil.copytree(
                "/var/lib/flatpak/overrides",
                folder / "flatpak-overrides-system",
                symlinks=True,
                ignore_dangling_symlinks=True,
                dirs_exist_ok=True,
            )
    if r.which("snap"):
        snaps = []
        for line in r.query(["snap", "list"]).lines()[1:]:
            cols = line.split()
            if cols and not re.match(r"^(core|snapd|bare|gnome-|gtk-common|kde-frameworks|mesa-)", cols[0]):
                snaps.append({"name": cols[0], "classic": "classic" in cols[-1]})
        write_json(folder / "snap.json", snaps)
    if r.which("nix"):
        _write(folder / "nix.txt", r.query(["nix", "profile", "list"]).out)
    if r.which("brew"):
        r.query(["brew", "bundle", "dump", "--force", f"--file={folder / 'Brewfile'}"], timeout=300)
        keep_chosen_brew(ctx, folder / "Brewfile")

    write_json(folder / "tools.json", [c for c in ctx.kb.tool_commands() if r.which(c)])
    write_json(folder / "distrobox.json", chosen_containers(ctx, list_containers(ctx)))

    if Path("/etc/skel").is_dir():
        shutil.copytree("/etc/skel", folder / "skel", symlinks=True, ignore_dangling_symlinks=True)
    _write(folder / "shell.txt", shell_snapshot(ctx))

    dev: dict[str, list[str]] = {}
    if r.which("pipx"):
        dev["pipx"] = [line.split()[0] for line in r.query(["pipx", "list", "--short"]).lines()]
    if r.which("uv"):
        dev["uv"] = [line.split()[0] for line in r.query(["uv", "tool", "list"]).lines() if not line.startswith("-")]
    py = r.which("python3")
    if py:
        dev["pip_user"] = r.query([py, "-m", "pip", "list", "--user", "--format=freeze"], timeout=60).lines()
    if r.which("npm"):
        res = r.query(["npm", "ls", "-g", "--depth=0", "--json"], timeout=60)
        try:
            dev["npm"] = sorted((json.loads(res.out).get("dependencies") or {}).keys())
        except ValueError:
            pass
    if r.which("cargo"):
        dev["cargo"] = [
            line.split()[0] for line in r.query(["cargo", "install", "--list"]).lines() if not line.startswith(" ")
        ]
    write_json(folder / "devtools.json", {k: v for k, v in dev.items() if v})

    write_json(folder / "services.json", {"system": services.enabled(r), "user": services.enabled(r, user=True)})
    if r.which("crontab"):
        res = r.query(["crontab", "-l"])
        if res.ok:
            _write(folder / "crontab.txt", res.out)
    write_json(folder / "groups.json", r.query(["id", "-nG"]).out.split())
    _write(folder / "fstab-data.txt", "\n".join(data_disks_fstab(ctx)))
    _write(folder / "hosts.txt", read_text("/etc/hosts"))
    _write(folder / "environment.txt", read_text("/etc/environment"))
    _write(folder / "cmdline.txt", "\n".join(read_text("/proc/cmdline").split()))
    write_json(folder / "settings.json", _settings(ctx))
    if r.which("lpstat"):
        _write(folder / "printers.txt", r.query(["lpstat", "-v"]).out)
    if r.which("firewall-cmd"):
        res = r.query(["firewall-cmd", "--list-all"], timeout=10)
        if res.ok:
            _write(folder / "firewall.txt", res.out)
    if r.which("virsh"):
        res = r.query(["virsh", "-c", "qemu:///system", "list", "--all", "--name"], timeout=10)
        if res.ok:
            write_json(folder / "vms.json", res.lines())

    etc = personal_etc_files(ctx)
    for entry in etc:
        if entry["readable"]:
            dest = folder / "etc" / entry["path"].lstrip("/")
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(entry["path"], dest)
            except OSError:
                entry["readable"] = False
    write_json(folder / "etc.json", etc)
    ctx.state["etc_unreadable"] = [e["path"] for e in etc if not e["readable"]]
    summary["etc"] = len(etc)

    walls = []
    for i, w in enumerate(_wallpapers(ctx), 1):
        name = f"{i}-{os.path.basename(w)}"
        try:
            (folder / "wallpapers").mkdir(exist_ok=True)
            shutil.copy2(w, folder / "wallpapers" / name)
            walls.append({"path": w, "file": name})
        except OSError:
            continue
    write_json(folder / "wallpapers.json", walls)
    write_json(
        folder / "desktop.json",
        {
            "desktop": sysi.desktop,
            "version": system.get("desktop_version", ""),
            "session": sysi.session_type,
            "avatar": _avatar(ctx, folder),
        },
    )

    images = appimage.find(ctx.source_root)
    write_json(folder / "appimages.json", [a.__dict__ for a in images])
    summary["appimages"] = images

    if r.which("dconf"):
        profile = ctx.tmp / "dconf-profile"
        profile.write_text("user-db:user\n")
        res = r.query(["dconf", "dump", "/"], env={"DCONF_PROFILE": str(profile)}, timeout=30)
        _write(folder / "dconf.ini", res.out)
    return summary


def appimage_covered(rel: str, plan: Any) -> bool:
    """True if the copy saves the file at ``rel`` (relative to the home) with the chosen folders or settings."""
    if plan is None:
        return True
    top = rel.split("/", 1)[0]
    if top.startswith("."):
        chosen = plan.items("config")
        return "_rest" in chosen or any(rel == c or rel.startswith(c.rstrip("/") + "/") for c in chosen)
    if "/" not in rel:
        return plan.has("folders", "_loose")
    return plan.has("folders", top)


def export_lists(ctx: RunContext, writer: Any) -> None:
    with ctx.events.step("lists", _("Lists of apps, packages and system settings")):
        folder = ctx.user_tmp("lists")
        summary = write_lists(ctx, folder)
        writer.put_dir("lists", folder)
        left_out = [a.path for a in summary.get("appimages", []) if not appimage_covered(a.path, ctx.state.get("plan"))]
        if left_out:
            ctx.events.warning(
                _(
                    "These AppImages are in folders that this copy leaves out, so they will not come back: {list}"
                ).format(list=", ".join(left_out))
            )
        ctx.events.ok(
            _("Lists: {packages} packages, {flatpak} Flatpak apps, {etc} personal files in /etc").format(
                packages=summary.get("packages", 0), flatpak=summary.get("flatpak", 0), etc=summary.get("etc", 0)
            )
        )
