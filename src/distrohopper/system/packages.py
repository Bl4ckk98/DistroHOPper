"""Package managers.

Every query is done once for all packages (the list of available names, the
list of installed names) and then compared in memory: asking the package
manager one package at a time takes minutes on large systems.

:func:`install_commands` builds the commands that install packages. The
privileged helper calls it itself from a manager id and a list of names, so
the administrator side never runs a command line made by the user side.
"""

from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from distrohopper.core.runner import Runner, read_text
from distrohopper.system.info import SystemInfo

PACKAGE_NAME = re.compile(r"^[A-Za-z0-9@._+][A-Za-z0-9@._+:-]{0,127}$")

# Managers that this program can drive automatically.
AUTOMATIC = ("pacman", "dnf", "rpm-ostree", "apt", "zypper", "xbps", "apk", "eopkg")


def valid_names(names: Iterable[str]) -> list[str]:
    return [n for n in names if PACKAGE_NAME.match(n)]


def _dnf(runner: Runner) -> str | None:
    return runner.which("dnf5") or runner.which("dnf")


def _strip_version(pkgver: str) -> str:
    """'foo-bar-1.2_3' (xbps) or 'foo-1.2-r0' (apk) to 'foo-bar' / 'foo'."""
    m = re.match(r"^(.+?)-[0-9][^-]*(-r[0-9]+)?$", pkgver)
    return m.group(1) if m else pkgver


@dataclass
class PackageManager:
    id: str
    runner: Runner
    root: Path = Path("/")

    # ------------------------------------------------------------ export

    def user_installed(self) -> list[str]:
        """Packages installed on purpose by the user (not as dependencies)."""
        r = self.runner
        out: list[str] = []
        if self.id == "pacman":
            out = r.query(["pacman", "-Qqen"]).lines()
        elif self.id == "dnf":
            dnf = _dnf(r)
            if dnf:
                out = r.query([dnf, "repoquery", "--userinstalled", "--qf", "%{name}\n"], timeout=300).lines()
        elif self.id == "rpm-ostree":
            res = r.query(["rpm-ostree", "status", "--json", "--booted"])
            try:
                deployment = json.loads(res.out)["deployments"][0]
                out = list(deployment.get("requested-packages") or [])
            except (ValueError, KeyError, IndexError):
                out = []
        elif self.id == "apt":
            out = r.query(["apt-mark", "showmanual"]).lines()
        elif self.id == "zypper":
            res = r.query(["zypper", "--quiet", "--no-refresh", "packages", "--userinstalled"], timeout=300)
            for line in res.lines():
                cols = [c.strip() for c in line.split("|")]
                if len(cols) > 3 and cols[2] and cols[2] != "Name" and not set(cols[2]) <= {"-", "+"}:
                    out.append(cols[2])
        elif self.id == "xbps":
            out = [_strip_version(x) for x in r.query(["xbps-query", "-m"]).lines()]
        elif self.id == "apk":
            out = [re.split(r"[<>=~]", x)[0] for x in read_text(self.root / "etc/apk/world").split()]
        elif self.id == "emerge":
            out = read_text(self.root / "var/lib/portage/world").split()
        return sorted({x.strip() for x in out if x.strip()})

    def foreign(self) -> list[str]:
        """Packages from outside the repositories (AUR on Arch)."""
        if self.id == "pacman":
            return sorted(self.runner.query(["pacman", "-Qqem"]).lines())
        return []

    def modified(self, paths: list[str]) -> set[str]:
        """Among ``paths`` (files that belong to a package), those the user changed."""
        r = self.runner
        out: set[str] = set()
        for path in paths:
            if self.id in ("dnf", "rpm-ostree", "zypper") and r.which("rpm"):
                for line in r.query(["rpm", "-Vf", "--nomtime", path], timeout=60).lines():
                    flags, _sep, rest = line.partition(" ")
                    if rest.strip().split()[-1:] == [path] and ("5" in flags or "S" in flags):
                        out.add(path)
            elif self.id == "pacman":
                owner = r.query(["pacman", "-Qqo", path]).out.strip()
                if owner:
                    for line in r.query(["pacman", "-Qkk", owner], timeout=60).lines():
                        if f" {path} (" in line and "mismatch" in line and "Modification time" not in line:
                            out.add(path)
            elif self.id == "apt":
                owner = r.query(["dpkg-query", "-S", path]).out.split(":", 1)[0].strip()
                if owner:
                    for line in r.query(["dpkg", "--verify", owner], timeout=60).lines():
                        if line.rstrip().endswith(f" {path}") and line[2:3] == "5":
                            out.add(path)
        return out

    def owned_files(self) -> set[str] | None:
        """Every file that belongs to a package, or None if we cannot tell."""
        r = self.runner
        if self.id in ("dnf", "rpm-ostree", "zypper") and r.which("rpm"):
            res = r.query(["rpm", "-qa", "--qf", "[%{FILENAMES}\n]"], timeout=300)
            return set(res.out.splitlines()) if res.ok else None
        if self.id == "pacman":
            res = r.query(["pacman", "-Qlq"], timeout=300)
            return {line.rstrip("/") for line in res.out.splitlines()} if res.ok else None
        if self.id == "apt":
            files: set[str] = set()
            info = self.root / "var/lib/dpkg/info"
            try:
                for lst in info.glob("*.list"):
                    files.update(read_text(lst).splitlines())
                for conf in info.glob("*.conffiles"):
                    files.update(read_text(conf).splitlines())
            except OSError:
                return None
            return files or None
        return None

    # ------------------------------------------------------------ restore

    def installed(self) -> set[str]:
        r = self.runner
        if self.id in ("dnf", "rpm-ostree", "zypper") and r.which("rpm"):
            return set(r.query(["rpm", "-qa", "--qf", "%{NAME}\n"], timeout=300).lines())
        if self.id == "pacman":
            return set(r.query(["pacman", "-Qq"]).lines())
        if self.id == "apt":
            res = r.query(["dpkg-query", "-W", "-f", "${Package}\t${db:Status-Abbrev}\n"], timeout=300)
            return {p for p, _, s in (line.partition("\t") for line in res.lines()) if s.startswith("ii")}
        if self.id == "xbps":
            return {
                _strip_version(line.split()[1])
                for line in r.query(["xbps-query", "-l"]).lines()
                if len(line.split()) > 1
            }
        if self.id == "apk":
            return set(r.query(["apk", "info", "-q"]).lines())
        if self.id == "eopkg":
            return {line.split()[0] for line in r.query(["eopkg", "li", "-N"]).lines() if line.split()}
        return set()

    def available(self) -> set[str] | None:
        """Every package name the repositories offer. None means "cannot tell": assume available."""
        r = self.runner
        if self.id == "pacman":
            res = r.query(["pacman", "-Slq"], timeout=300)
            return set(res.lines()) if res.ok else None
        if self.id in ("dnf", "rpm-ostree"):
            dnf = _dnf(r)
            if not dnf:
                return None
            res = r.query([dnf, "repoquery", "--available", "-q", "--qf", "%{name}\n"], timeout=600)
            return set(res.lines()) if res.ok and res.out.strip() else None
        if self.id == "apt":
            res = r.query(["apt-cache", "pkgnames"], timeout=300)
            return set(res.lines()) if res.ok else None
        if self.id == "zypper":
            res = r.query(["zypper", "--no-refresh", "--quiet", "search", "-t", "package"], timeout=600)
            names = set()
            for line in res.lines():
                cols = [c.strip() for c in line.split("|")]
                if len(cols) > 2 and cols[1] and cols[1] != "Name" and not set(cols[1]) <= {"-", "+"}:
                    names.add(cols[1])
            return names if res.ok else None
        if self.id == "xbps":
            res = r.query(["xbps-query", "-Rs", "."], timeout=300)
            return (
                {_strip_version(line.split()[1]) for line in res.lines() if len(line.split()) > 1} if res.ok else None
            )
        if self.id == "apk":
            res = r.query(["apk", "search", "-q"], timeout=300)
            return {_strip_version(x) for x in res.lines()} if res.ok else None
        return None

    def provides(self, names: list[str]) -> set[str]:
        """Among ``names`` (not found by exact name), those that some package provides."""
        r = self.runner
        found: set[str] = set()
        for name in names[:60]:
            if self.id == "pacman":
                if r.query(["pacman", "-Sp", "--print-format", "%n", "--", name]).ok:
                    found.add(name)
            elif self.id in ("dnf", "rpm-ostree") and _dnf(r):
                if r.query([_dnf(r) or "dnf", "repoquery", "-q", "--whatprovides", name]).out.strip():
                    found.add(name)
        return found


def for_system(info: SystemInfo, runner: Runner) -> PackageManager:
    return PackageManager(info.package_manager, runner)


def aur_available(names: list[str], timeout: float = 20) -> set[str] | None:
    """Ask the AUR web service about many packages at once. None when offline."""
    found: set[str] = set()
    for start in range(0, len(names), 100):
        chunk = names[start : start + 100]
        query = urllib.parse.urlencode([("arg[]", n) for n in chunk])
        url = f"https://aur.archlinux.org/rpc/v5/info?{query}"
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                data = json.load(resp)
        except (OSError, ValueError):
            return None
        found.update(r.get("Name", "") for r in data.get("results", []))
    return found


def install_commands(
    manager: str, names: list[str], which: dict[str, str | None]
) -> list[tuple[list[str], dict[str, str]]]:
    """Commands (with extra environment) that install ``names``; [] if unsupported.

    ``which`` maps tool names to their path (so tests can provide fakes).
    """
    names = valid_names(names)
    if not names:
        return []
    env: dict[str, str] = {}
    if manager == "pacman":
        cmds = [["pacman", "-Syu", "--needed", "--noconfirm", *names]]
    elif manager == "dnf":
        cmds = [["dnf5" if which.get("dnf5") else "dnf", "install", "-y", *names]]
    elif manager == "rpm-ostree":
        cmds = [["rpm-ostree", "install", "--idempotent", "--allow-inactive", *names]]
    elif manager == "apt":
        env = {"DEBIAN_FRONTEND": "noninteractive", "NEEDRESTART_MODE": "a"}
        cmds = [["apt-get", "update"], ["apt-get", "install", "-y", *names]]
    elif manager == "zypper":
        if which.get("transactional-update"):
            # --continue builds on the latest snapshot: without it every call starts again from the running
            # system, and a second call (one package at a time, after a failure) would drop what the first added.
            cmds = [["transactional-update", "--non-interactive", "--continue", "pkg", "install", *names]]
        else:
            cmds = [["zypper", "--non-interactive", "install", "--auto-agree-with-licenses", *names]]
    elif manager == "xbps":
        cmds = [["xbps-install", "-Sy", *names]]
    elif manager == "apk":
        cmds = [["apk", "add", *names]]
    elif manager == "eopkg":
        cmds = [["eopkg", "install", "-y", *names]]
    else:
        return []
    return [(c, env) for c in cmds]


def rpm_ostree_check(names: list[str]) -> list[str]:
    """A command that resolves the installation of ``names`` with rpm-ostree, without changing the system."""
    return ["rpm-ostree", "install", "--dry-run", "--idempotent", "--allow-inactive", *valid_names(names)]


def can_install(info: SystemInfo) -> bool:
    """Whether packages can be added here: some image-based systems (SteamOS, an image without
    rpm-ostree) keep the system read-only and accept no package at all."""
    return info.package_manager in AUTOMATIC and (not info.atomic or info.layering)


def needs_reboot_after_install(manager: str, which: dict[str, str | None]) -> bool:
    return manager == "rpm-ostree" or (manager == "zypper" and bool(which.get("transactional-update")))
