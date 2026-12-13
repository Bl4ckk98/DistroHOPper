"""Operations that run as administrator.

The helper accepts only the operations in :data:`OPERATIONS`. Each one
checks its arguments (names, paths, formats) and builds its own commands:
the user side asks for "install these packages", never "run this command".
Files that are replaced are kept next to the original as
``<file>.before-distrohopper-<date>``.

For tests, ``DISTROHOPPER_TEST_ROOT`` points the operations at a fake root
folder; it is ignored when the helper really runs as root.
"""

from __future__ import annotations

import grp
import os
import pwd
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from distrohopper.knowledge import KnowledgeBase
from distrohopper.snapshot.btrfs import BTRFS_SUBVOLUME_INODE, SNAPSHOT_NAME
from distrohopper.system.flatpak import FLATHUB_URL
from distrohopper.system.packages import install_commands, rpm_ostree_check, valid_names

Say = Callable[[str], None]


class OpError(Exception):
    pass


class Context:
    def __init__(self, uid: int, say: Say, root: Path = Path("/"), test: bool = False):
        self.uid = uid
        self.say = say
        self.root = root
        self.test = test
        self.stamp = time.strftime("%Y%m%d-%H%M%S")
        self.user = pwd.getpwuid(uid)
        self.kb = KnowledgeBase.load(None)  # built-in tables only: user files cannot widen what root does

    def path(self, absolute: str) -> Path:
        """Map an absolute system path into the (possibly fake) root."""
        return self.root / absolute.lstrip("/")

    def run(
        self, args: list[str], env: dict[str, str] | None = None, check: bool = False, timeout: float | None = None
    ) -> int:
        if self.test:
            self.say(f"[test] {' '.join(args)}")
            return 0
        full_env = {
            "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
            "LC_ALL": "C.UTF-8",
            **(env or {}),
        }
        proc = subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            env=full_env,
            text=True,
            errors="replace",
        )
        assert proc.stdout is not None
        for line in proc.stdout:
            if line.strip():
                self.say(line.rstrip())
        rc = proc.wait(timeout=timeout)
        if check and rc != 0:
            raise OpError(f"{args[0]} failed (exit code {rc})")
        return rc

    def which(self) -> dict[str, str | None]:
        return {
            n: shutil.which(n) for n in ("dnf5", "dnf", "transactional-update", "flatpak", "snap", "nmcli", "visudo")
        }

    def backup(self, target: Path) -> None:
        if target.exists() or target.is_symlink():
            shutil.copy2(
                target, target.with_name(f"{target.name}.before-distrohopper-{self.stamp}"), follow_symlinks=False
            )

    def user_dir(self, value: Any) -> Path:
        """A folder that belongs to the user (staging areas sent by the user side)."""
        p = Path(str(value))
        if not p.is_absolute() or ".." in p.parts:
            raise OpError("bad folder")
        st = p.lstat()
        if not stat.S_ISDIR(st.st_mode) or (st.st_uid != self.uid and not self.test):
            raise OpError("the folder must belong to the user")
        return p


def _read_nofollow(path: Path) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as fh:
        return fh.read()


def _install(ctx: Context, data: bytes, dest: Path, mode: int, owner: tuple[int, int] = (0, 0)) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix=f".{dest.name}.")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, mode)
        if not ctx.test:
            os.chown(tmp, *owner)
        os.replace(tmp, dest)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _copy_tree(
    ctx: Context, src: Path, dest: Path, overwrite: bool = True, dir_mode: int = 0o700, file_mode: int | None = 0o600
) -> int:
    """Copy a user-staged tree into a system folder, as root:root, without following links."""
    n = 0
    for dirpath, _dirnames, filenames in os.walk(src, followlinks=False):
        rel = Path(dirpath).relative_to(src)
        target_dir = dest / rel
        target_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(target_dir, dir_mode)
        if not ctx.test:
            os.chown(target_dir, 0, 0)
        for name in filenames:
            s = Path(dirpath) / name
            if s.is_symlink():
                continue
            t = target_dir / name
            if t.exists() and not overwrite:
                continue
            mode = file_mode if file_mode is not None else stat.S_IMODE(s.lstat().st_mode) & 0o755
            _install(ctx, _read_nofollow(s), t, mode)
            n += 1
    return n


# ---------------------------------------------------------------- packages


def op_ping(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    return {"uid": ctx.uid, "euid": os.geteuid()}


def op_packages_install(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    manager = str(args.get("manager", ""))
    names = valid_names(args.get("names") or [])
    which = ctx.which()
    cmds = install_commands(manager, names, which)
    if not cmds:
        raise OpError(f"cannot install packages with {manager}")
    ok = all(ctx.run(cmd, env) == 0 for cmd, env in cmds)
    if ok:
        return {"installed": names, "failed": []}
    if len(names) == 1:
        return {"installed": [], "failed": names}
    if manager == "rpm-ostree":
        # One transaction for everything: a single package that cannot be added stops all the others.
        # Find the ones that can be added without touching the system, then add them in one go.
        ctx.say("Looking for the packages that stop the installation")
        mid = len(names) // 2
        good = _rpm_ostree_installable(ctx, names[:mid]) + _rpm_ostree_installable(ctx, names[mid:])
        if good and all(ctx.run(cmd, env) == 0 for cmd, env in install_commands(manager, good, which)):
            return {"installed": good, "failed": [n for n in names if n not in good]}
        return {"installed": [], "failed": names}
    installed, failed = [], []
    for name in names:
        single = install_commands(manager, [name], which)
        if all(ctx.run(cmd, env) == 0 for cmd, env in single[-1:]):
            installed.append(name)
        else:
            failed.append(name)
    return {"installed": installed, "failed": failed}


def _rpm_ostree_installable(ctx: Context, names: list[str]) -> list[str]:
    """The packages among ``names`` that rpm-ostree can add, found by halves with --dry-run."""
    if not names:
        return []
    if ctx.run(rpm_ostree_check(names)) == 0:
        return names
    if len(names) == 1:
        return []
    mid = len(names) // 2
    return _rpm_ostree_installable(ctx, names[:mid]) + _rpm_ostree_installable(ctx, names[mid:])


_REF = re.compile(r"^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]*){0,3}$")
_REMOTE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def op_flatpak_install(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    remote = str(args.get("remote", "flathub"))
    refs = [r for r in (args.get("refs") or []) if _REF.match(str(r))]
    url = str(args.get("url") or "")
    if not _REMOTE.match(remote) or not refs:
        raise OpError("bad Flatpak remote or apps")
    ctx.run(["flatpak", "remote-add", "--system", "--if-not-exists", "flathub", FLATHUB_URL])
    if remote != "flathub" and url.startswith("https://"):
        ctx.run(["flatpak", "remote-add", "--system", "--if-not-exists", remote, url])
    base = ["flatpak", "install", "--system", "-y", "--noninteractive"]
    if len(refs) > 1 and ctx.run([*base, remote, *refs]) == 0:
        return {"installed": refs, "failed": []}
    installed, failed = [], []
    for ref in refs:
        if ctx.run([*base, remote, ref]) == 0 or ctx.run([*base, "flathub", ref.split("//")[0]]) == 0:
            installed.append(ref)
        else:
            failed.append(ref)
    return {"installed": installed, "failed": failed}


def op_flatpak_override(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    app = str(args.get("app", ""))
    if not re.fullmatch(r"(global|[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+){2,})", app):
        raise OpError("bad app id")
    src = Path(str(args.get("file", "")))
    ctx.user_dir(src.parent)
    data = _read_nofollow(src)
    if len(data) > 1 << 20:
        raise OpError("override too large")
    _install(ctx, data, ctx.path(f"/var/lib/flatpak/overrides/{app}"), 0o644)
    return {}


def op_snap_install(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    names = valid_names([str(args.get("name", ""))])
    if not names:
        raise OpError("bad snap name")
    cmd = ["snap", "install", names[0]] + (["--classic"] if args.get("classic") else [])
    return {"ok": ctx.run(cmd) == 0}


# ---------------------------------------------------------------- reading system data

SYSTEM_ITEMS: dict[str, list[str]] = {
    "wifi": ["/etc/NetworkManager/system-connections"],
    "bluetooth": ["/var/lib/bluetooth"],
    "sshhost": ["/etc/ssh"],  # only ssh_host_* keys are taken, see below
    "tailscale": ["/var/lib/tailscale/tailscaled.state"],
    "printers": ["/etc/cups/printers.conf", "/etc/cups/ppd"],
    "iwd": ["/var/lib/iwd"],
    "wireguard": ["/etc/wireguard"],
}
_NEVER = ("/etc/shadow", "/etc/gshadow", "/etc/passwd", "/etc/group", "/etc/sudoers", "/etc/security/opasswd")


def _etc_allowed(ctx: Context, path: str) -> bool:
    if path in _NEVER or ".." in path or not path.startswith("/etc/"):
        return False
    if path in (ctx.kb.system("etc_files") or []):
        return True
    return any(path.startswith(d.rstrip("/") + "/") for d in ctx.kb.system("etc_dirs") or [])


def op_system_collect(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    """Pack the selected system data into a tar file owned by the user (to be encrypted by the user side)."""
    dest = Path(str(args.get("dest", "")))
    ctx.user_dir(dest.parent)
    members: list[str] = []
    for item in args.get("items") or []:
        for p in SYSTEM_ITEMS.get(str(item), []):
            real = ctx.path(p)
            if item == "sshhost":
                members += [f"{p}/{f.name}" for f in sorted(real.glob("ssh_host_*")) if f.is_file()]
            elif real.exists():
                members.append(p)
    members += [p for p in (str(x) for x in args.get("etc") or []) if _etc_allowed(ctx, p) and ctx.path(p).is_file()]
    fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix=".system-")
    os.close(fd)
    with tarfile.open(tmp, "w") as tar:
        for m in members:
            tar.add(ctx.path(m), arcname=m.lstrip("/"), recursive=True)
    os.chmod(tmp, 0o600)
    if not ctx.test:
        os.chown(tmp, ctx.uid, -1)
    os.replace(tmp, dest)
    return {"members": members}


# ---------------------------------------------------------------- restoring system data


def _strip_hardware(text: str) -> str:
    """Drop the bindings to a specific network card, which do not exist on another computer."""
    out = []
    section = ""
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("["):
            section = s
        key = s.split("=", 1)[0].strip()
        if section in ("[connection]",) and key == "interface-name":
            continue
        if section in ("[ethernet]", "[wifi]", "[802-3-ethernet]", "[802-11-wireless]") and key in (
            "mac-address",
            "cloned-mac-address-blacklist",
            "mac-address-blacklist",
        ):
            continue
        out.append(line)
    return "\n".join(out) + "\n"


def op_network_restore(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    src = ctx.user_dir(args.get("dir")) / "etc/NetworkManager/system-connections"
    dest = ctx.path("/etc/NetworkManager/system-connections")
    if not dest.parent.is_dir():
        raise OpError("NetworkManager is not installed")
    existing_ids = set()
    for f in dest.glob("*") if dest.is_dir() else []:
        for line in f.read_text(errors="replace").splitlines():
            if line.startswith("id="):
                existing_ids.add(line[3:].strip())
    added, skipped = [], []
    for f in sorted(src.glob("*")) if src.is_dir() else []:
        if f.is_symlink() or not f.is_file():
            continue
        text = _read_nofollow(f).decode("utf-8", "replace")
        conn_id = next((line[3:].strip() for line in text.splitlines() if line.startswith("id=")), f.name)
        if (dest / f.name).exists() or conn_id in existing_ids:
            skipped.append(conn_id)
            continue
        if args.get("strip_hardware"):
            text = _strip_hardware(text)
        _install(ctx, text.encode(), dest / f.name, 0o600)
        added.append(conn_id)
    if added:
        ctx.run(["nmcli", "connection", "reload"])
    return {"added": added, "skipped": skipped}


def op_bluetooth_restore(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    adapter = str(args.get("adapter", "")).upper()
    if not re.fullmatch(r"([0-9A-F]{2}:){5}[0-9A-F]{2}", adapter):
        raise OpError("bad adapter address")
    src = ctx.user_dir(args.get("dir")) / "var/lib/bluetooth" / adapter
    if not src.is_dir():
        raise OpError("no pairings saved for this adapter")
    n = _copy_tree(ctx, src, ctx.path(f"/var/lib/bluetooth/{adapter}"))
    ctx.run(["systemctl", "try-restart", "bluetooth.service"])
    return {"files": n}


def op_ssh_host_keys(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    src = ctx.user_dir(args.get("dir")) / "etc/ssh"
    n = 0
    for f in sorted(src.glob("ssh_host_*")):
        if f.is_symlink() or not f.is_file() or not re.fullmatch(r"ssh_host_[a-z0-9]+_key(\.pub)?", f.name):
            continue
        target = ctx.path(f"/etc/ssh/{f.name}")
        ctx.backup(target)
        _install(ctx, _read_nofollow(f), target, 0o644 if f.name.endswith(".pub") else 0o600)
        n += 1
    ctx.run(["systemctl", "try-restart", "sshd.service", "ssh.service"])
    return {"files": n}


def op_tailscale_restore(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    src = ctx.user_dir(args.get("dir")) / "var/lib/tailscale/tailscaled.state"
    ctx.run(["systemctl", "stop", "tailscaled.service"])
    _install(ctx, _read_nofollow(src), ctx.path("/var/lib/tailscale/tailscaled.state"), 0o600)
    ctx.run(["systemctl", "enable", "--now", "tailscaled.service"])
    return {}


def op_cups_restore(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    base = ctx.user_dir(args.get("dir")) / "etc/cups"
    if not ctx.path("/etc/cups").is_dir():
        raise OpError("CUPS is not installed")
    ctx.run(["systemctl", "stop", "cups.service"])
    conf = ctx.path("/etc/cups/printers.conf")
    ctx.backup(conf)
    lp = grp.getgrnam("lp").gr_gid if _group_exists("lp") else 0
    _install(ctx, _read_nofollow(base / "printers.conf"), conf, 0o600, (0, lp))
    if (base / "ppd").is_dir():
        _copy_tree(ctx, base / "ppd", ctx.path("/etc/cups/ppd"), dir_mode=0o755, file_mode=0o640)
    ctx.run(["systemctl", "enable", "--now", "cups.service", "cups.socket"])
    return {}


def op_iwd_restore(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    src = ctx.user_dir(args.get("dir")) / "var/lib/iwd"
    n = _copy_tree(ctx, src, ctx.path("/var/lib/iwd"), overwrite=False)
    ctx.run(["systemctl", "try-restart", "iwd.service"])
    return {"files": n}


def op_wireguard_restore(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    src = ctx.user_dir(args.get("dir")) / "etc/wireguard"
    return {"files": _copy_tree(ctx, src, ctx.path("/etc/wireguard"), overwrite=False)}


def op_etc_install(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    path = str(args.get("path", ""))
    if not _etc_allowed(ctx, path):
        raise OpError(f"{path} is not a file this program restores")
    src = Path(str(args.get("source", "")))
    ctx.user_dir(src.parent)
    data = _read_nofollow(src)
    mode = int(args.get("mode", 0o644)) & 0o755
    if path.startswith("/etc/sudoers.d/"):
        mode = 0o440
        if not ctx.test and shutil.which("visudo"):
            with tempfile.NamedTemporaryFile(prefix="distrohopper-sudoers-") as fh:
                fh.write(data)
                fh.flush()
                if subprocess.run(["visudo", "-cf", fh.name], capture_output=True).returncode != 0:
                    raise OpError(f"{path}: the sudo rules are not valid here, the file was not installed")
    target = ctx.path(path)
    ctx.backup(target)
    _install(ctx, data, target, mode)
    if path.startswith("/etc/systemd/"):
        ctx.run(["systemctl", "daemon-reload"])
    return {}


_SYSTEM_MOUNT = re.compile(r"^/(boot|efi|boot/efi|home|var|usr|tmp|root|srv|opt|sysroot|etc|nix|proc|sys|dev|run)?$")


def op_fstab_add(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    fstab = ctx.path("/etc/fstab")
    current = fstab.read_text(errors="replace") if fstab.exists() else ""
    mounted = {
        line.split()[1]
        for line in current.splitlines()
        if line.strip() and not line.lstrip().startswith("#") and len(line.split()) > 1
    }
    new_lines, mountpoints = [], []
    for raw in args.get("lines") or []:
        fields = str(raw).split()
        if len(fields) < 4 or len(fields) > 6 or "\n" in str(raw):
            raise OpError(f"bad fstab line: {raw}")
        spec, mp, _fstype, opts = fields[:4]
        if not mp.startswith("/") or _SYSTEM_MOUNT.match(mp) or mp in mounted:
            continue
        if not re.fullmatch(r"(UUID|LABEL|PARTUUID|PARTLABEL)=[^\s]+|/dev/[^\s]+", spec):
            raise OpError(f"unsupported device in fstab line: {spec}")
        if "nofail" not in opts.split(","):
            fields[3] = opts + ",nofail"
        new_lines.append("\t".join(fields))
        mountpoints.append(mp)
    if not new_lines:
        return {"added": []}
    candidate = current.rstrip("\n") + f"\n# Added by DistroHOPper {ctx.stamp}\n" + "\n".join(new_lines) + "\n"
    with tempfile.NamedTemporaryFile("w", prefix="distrohopper-fstab-", delete=False) as fh:
        fh.write(candidate)
        name = fh.name
    try:
        if (
            not ctx.test
            and subprocess.run(["findmnt", "--verify", "--tab-file", name], capture_output=True).returncode != 0
        ):
            raise OpError("the new fstab did not pass findmnt --verify, nothing was changed")
    finally:
        os.unlink(name)
    ctx.backup(fstab)
    _install(ctx, candidate.encode(), fstab, 0o644)
    ctx.run(["systemctl", "daemon-reload"])
    for mp in mountpoints:
        ctx.path(mp).mkdir(parents=True, exist_ok=True)
        ctx.run(["mount", mp])
    return {"added": mountpoints}


def _append_lines(ctx: Context, path: str, lines: list[str], pattern: re.Pattern[str]) -> dict[str, Any]:
    target = ctx.path(path)
    current = target.read_text(errors="replace") if target.exists() else ""
    have = {line.strip() for line in current.splitlines()}
    add = [line.strip() for line in lines if pattern.match(line.strip()) and line.strip() not in have]
    if not add:
        return {"added": 0}
    ctx.backup(target)
    text = current.rstrip("\n") + f"\n# Added by DistroHOPper {ctx.stamp}\n" + "\n".join(add) + "\n"
    _install(ctx, text.encode(), target, 0o644)
    return {"added": len(add)}


def op_hosts_append(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    return _append_lines(
        ctx, "/etc/hosts", list(args.get("lines") or []), re.compile(r"^[0-9a-fA-F:.]+\s+[A-Za-z0-9._\s-]+$")
    )


def op_environment_append(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    return _append_lines(
        ctx, "/etc/environment", list(args.get("lines") or []), re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=[^\x00\n]*$")
    )


_UNIT = re.compile(r"^[A-Za-z0-9:_.@\\-]+\.(service|socket|timer|path)$")


def op_services_enable(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    ok, failed = [], []
    for unit in args.get("units") or []:
        unit = str(unit)
        if not _UNIT.match(unit):
            failed.append(unit)
            continue
        (ok if ctx.run(["systemctl", "enable", "--now", unit]) == 0 else failed).append(unit)
    return {"enabled": ok, "failed": failed}


def op_system_settings(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    done = []
    if "hostname" in args:
        name = str(args["hostname"])
        if not re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9-]{0,62})", name):
            raise OpError("bad computer name")
        ctx.run(["hostnamectl", "set-hostname", name], check=True)
        done.append("hostname")
    if "timezone" in args:
        tz = str(args["timezone"])
        if ".." in tz or not re.fullmatch(r"[A-Za-z0-9_+/-]+", tz) or not (Path("/usr/share/zoneinfo") / tz).is_file():
            raise OpError("unknown time zone")
        ctx.run(["timedatectl", "set-timezone", tz], check=True)
        done.append("timezone")
    if args.get("local_rtc"):
        ctx.run(["timedatectl", "set-local-rtc", "1"], check=True)
        done.append("local_rtc")
    if "locale" in args:
        lang = str(args["locale"])
        if not re.fullmatch(r"[A-Za-z]{2,3}(_[A-Za-z]{2})?(\.[A-Za-z0-9-]+)?(@[a-z]+)?", lang):
            raise OpError("bad language")
        ctx.run(["localectl", "set-locale", f"LANG={lang}"], check=True)
        done.append("locale")
    if "keymap" in args:
        km = str(args["keymap"])
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", km):
            raise OpError("bad keyboard layout")
        ctx.run(["localectl", "set-keymap", km], check=True)
        done.append("keymap")
    if "x11_keymap" in args:
        parts = args["x11_keymap"] if isinstance(args["x11_keymap"], dict) else {}
        fields = [str(parts.get(k, "")) for k in ("layout", "model", "variant", "options")]
        if not fields[0] or not all(re.fullmatch(r"[A-Za-z0-9_,:()+-]{0,200}", f) for f in fields):
            raise OpError("bad keyboard layout")
        while fields and not fields[-1]:
            fields.pop()
        ctx.run(["localectl", "set-x11-keymap", *fields], check=True)
        done.append("x11_keymap")
    return {"done": done}


_IMAGE_MAGIC = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF8", b"RIFF")


def op_user_avatar(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    """The user's picture on the login screen (AccountsService, read by GDM and SDDM)."""
    src = Path(str(args.get("source", "")))
    ctx.user_dir(src.parent)
    data = _read_nofollow(src)
    if not data or len(data) > 2_000_000 or not data.startswith(_IMAGE_MAGIC):
        raise OpError("the picture is not a PNG, JPEG, GIF or WebP image")
    name = ctx.user.pw_name
    _install(ctx, data, ctx.path(f"/var/lib/AccountsService/icons/{name}"), 0o644)
    users = ctx.path(f"/var/lib/AccountsService/users/{name}")
    lines = users.read_text(errors="replace").splitlines() if users.exists() else ["[User]"]
    if not any(line.strip() == "[User]" for line in lines):
        lines.insert(0, "[User]")
    icon_line = f"Icon=/var/lib/AccountsService/icons/{name}"
    lines = [line for line in lines if not line.startswith("Icon=")]
    lines.insert(lines.index("[User]") + 1, icon_line)
    ctx.backup(users)
    _install(ctx, ("\n".join(lines) + "\n").encode(), users, 0o600)
    return {}


def _group_exists(name: str) -> bool:
    try:
        grp.getgrnam(name)
        return True
    except KeyError:
        return False


def op_user_groups(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    groups = [g for g in (str(x) for x in args.get("groups") or []) if re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", g)]
    etc_group = ctx.path("/etc/group")
    lib_group = ctx.path("/usr/lib/group")  # image-based Fedora keeps system groups there
    usable = []
    for g in groups:
        if _group_exists(g):
            usable.append(g)
        elif lib_group.exists():
            line = next((x for x in lib_group.read_text().splitlines() if x.startswith(f"{g}:")), "")
            if line:
                ctx.backup(etc_group)
                with open(etc_group, "a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
                usable.append(g)
    if usable:
        ctx.run(["usermod", "-aG", ",".join(usable), ctx.user.pw_name], check=True)
    return {"groups": usable}


def op_user_shell(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    shell = str(args.get("shell", ""))
    shells = ctx.path("/etc/shells").read_text(errors="replace").split() if ctx.path("/etc/shells").exists() else []
    if shell not in shells:
        raise OpError(f"{shell} is not listed in /etc/shells")
    ctx.run(["usermod", "-s", shell, ctx.user.pw_name], check=True)
    return {}


def op_user_subids(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    subuid = ctx.path("/etc/subuid")
    text = subuid.read_text() if subuid.exists() else ""
    if any(line.startswith(f"{ctx.user.pw_name}:") for line in text.splitlines()):
        return {"added": False}
    end = 100000
    for line in text.splitlines():
        parts = line.split(":")
        if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
            end = max(end, int(parts[1]) + int(parts[2]))
    span = f"{end}-{end + 65535}"
    ctx.run(["usermod", "--add-subuids", span, "--add-subgids", span, ctx.user.pw_name], check=True)
    return {"added": True}


def op_home_link(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    old = str(args.get("old", ""))
    if not re.fullmatch(r"/(var/home|home|usr/home|Users)/[A-Za-z0-9._-]+", old):
        raise OpError("bad old home path")
    target = ctx.path(old)
    if target.exists() or target.is_symlink():
        return {"created": False}
    target.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(ctx.user.pw_dir, target)
    return {"created": True}


def op_brew_prefix(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    prefix = ctx.path("/home/linuxbrew/.linuxbrew")
    prefix.mkdir(parents=True, exist_ok=True)
    if not ctx.test:
        for p in (prefix.parent, prefix):
            os.chown(p, ctx.uid, ctx.user.pw_gid)
    return {"path": str(prefix)}


def _check_subvolume(ctx: Context, value: Any) -> Path:
    sub = Path(str(value))
    if not sub.is_absolute() or ".." in sub.parts:
        raise OpError("bad subvolume")
    if not ctx.test and sub.stat().st_ino != BTRFS_SUBVOLUME_INODE:
        raise OpError("not a btrfs subvolume")
    home = Path(ctx.user.pw_dir).resolve()
    if home != sub and sub not in home.parents:
        raise OpError("the subvolume does not contain the user's home")
    return sub


def op_btrfs_snapshot(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    sub = _check_subvolume(ctx, args.get("subvolume"))
    snap = sub / SNAPSHOT_NAME
    if snap.exists():
        ctx.run(["btrfs", "subvolume", "delete", str(snap)], check=True)
    ctx.run(["btrfs", "subvolume", "snapshot", "-r", str(sub), str(snap)], check=True)
    return {"path": str(snap)}


def op_btrfs_delete(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    sub = _check_subvolume(ctx, args.get("subvolume"))
    snap = sub / SNAPSHOT_NAME
    if snap.exists():
        ctx.run(["btrfs", "subvolume", "delete", str(snap)], check=True)
    return {}


OPERATIONS: dict[str, Callable[[Context, dict[str, Any]], dict[str, Any]]] = {
    "ping": op_ping,
    "packages.install": op_packages_install,
    "flatpak.install": op_flatpak_install,
    "flatpak.override": op_flatpak_override,
    "snap.install": op_snap_install,
    "system.collect": op_system_collect,
    "network.restore": op_network_restore,
    "bluetooth.restore": op_bluetooth_restore,
    "ssh.host_keys": op_ssh_host_keys,
    "tailscale.restore": op_tailscale_restore,
    "cups.restore": op_cups_restore,
    "iwd.restore": op_iwd_restore,
    "wireguard.restore": op_wireguard_restore,
    "etc.install": op_etc_install,
    "fstab.add": op_fstab_add,
    "hosts.append": op_hosts_append,
    "environment.append": op_environment_append,
    "services.enable": op_services_enable,
    "system.settings": op_system_settings,
    "user.groups": op_user_groups,
    "user.shell": op_user_shell,
    "user.subids": op_user_subids,
    "home.link": op_home_link,
    "brew.prefix": op_brew_prefix,
    "btrfs.snapshot": op_btrfs_snapshot,
    "btrfs.delete": op_btrfs_delete,
    "user.avatar": op_user_avatar,
}
