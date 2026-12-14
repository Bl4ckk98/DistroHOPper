"""Keys and passwords, and the system data only the administrator can read.

In a restic copy everything is encrypted already. In a mirror these two
sections become single files in secure/, encrypted with the copy password
(or, if the user chose so, plain files readable only by them).
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tarfile
from pathlib import Path
from typing import Any

from distrohopper.core.i18n import _
from distrohopper.core.model import Default, Group, Item, Section
from distrohopper.core.patterns import Matcher
from distrohopper.core.runner import read_text
from distrohopper.engine.context import RunContext
from distrohopper.modules.base import Module, record, report_tree
from distrohopper.modules.common import progress, sizes
from distrohopper.modules.session import stop_desktop_services
from distrohopper.storage import crypto
from distrohopper.storage.base import CopyReader, CopyWriter
from distrohopper.storage.merge import merge_tree

SECRETS = {
    ".ssh": "SSH keys",
    ".gnupg": "GPG keys",
    ".git-credentials": "Git credentials",
    ".netrc": ".netrc credentials",
    ".pgpass": "PostgreSQL passwords",
    ".aws": "AWS credentials",
    ".kube": "Kubernetes configuration",
    ".docker": "Docker credentials",
    ".password-store": "pass password store",
    ".local/share/kwalletd": "KDE Wallet (browser, Wi-Fi and app passwords)",
    ".local/share/keyrings": "GNOME Keyring",
    ".config/gh": "GitHub CLI login",
}


def _label(key: str) -> str:
    labels = {
        ".ssh": _("SSH keys"),
        ".gnupg": _("GPG keys"),
        ".git-credentials": _("Git credentials"),
        ".netrc": _(".netrc credentials"),
        ".pgpass": _("PostgreSQL passwords"),
        ".aws": _("AWS credentials"),
        ".kube": _("Kubernetes configuration"),
        ".docker": _("Docker credentials"),
        ".password-store": _("pass password store"),
        ".local/share/kwalletd": _("KDE Wallet (browser, Wi-Fi and app passwords)"),
        ".local/share/keyrings": _("GNOME Keyring"),
        ".config/gh": _("GitHub CLI login"),
    }
    return labels.get(key, key)


def secrets_mode(ctx: RunContext, writer: CopyWriter | None = None) -> str:
    """ "encrypt", "plain" or "skip" for this run."""
    if writer is not None and writer.encrypts_everything:
        return "skip" if ctx.state.get("skip_secrets") else "encrypt"
    if ctx.state.get("skip_secrets"):
        return "skip"
    return "encrypt" if ctx.state.get("password") else "plain"


def _tar(source_root: Path, roots: list[str], dest: Path, excludes: Matcher) -> None:
    def keep(info: tarfile.TarInfo) -> tarfile.TarInfo | None:
        if info.isdev() or info.isfifo() or excludes.excluded(info.name, info.isdir()):
            return None
        info.uid = info.gid = 0
        info.uname = info.gname = ""
        return info

    with tarfile.open(dest, "w") as tar:
        for r in roots:
            if os.path.lexists(source_root / r):
                tar.add(source_root / r, arcname=r, filter=keep)
    os.chmod(dest, 0o600)


def _extract(archive: Path, dest: Path, members: list[str] | None = None) -> None:
    with tarfile.open(archive) as tar:
        chosen = None
        if members:
            chosen = [
                m
                for m in tar.getmembers()
                if any(m.name == r or m.name.startswith(r.rstrip("/") + "/") for r in members)
            ]
        tar.extractall(dest, members=chosen, filter="data")


def open_secure(ctx: RunContext, copy: CopyReader, name: str) -> Path | None:
    """The plain tar of secure/<name>, decrypted into the run's private folder if needed."""
    info = (copy.manifest.get("secure") or {}).get(name) or {}
    folder = copy.secure
    if info.get("encrypted"):
        src = folder / f"{name}.tar.gpg"
        password = ctx.state.get("password") or ""
        if not password or not src.is_file():
            return None
        out = ctx.user_tmp("secure") / f"{name}.tar"
        try:
            crypto.decrypt_file(src, out, password)
        except crypto.CryptoError:
            return None
        return out
    src = folder / f"{name}.tar"
    return src if src.is_file() else None


def save_secure(ctx: RunContext, writer: CopyWriter, manifest: dict[str, Any], name: str, plain_tar: Path) -> bool:
    mode = secrets_mode(ctx, writer)
    try:
        if mode == "encrypt" and not writer.encrypts_everything:
            enc = plain_tar.with_suffix(".tar.gpg")
            crypto.encrypt_file(plain_tar, enc, ctx.state["password"])
            writer.put_file(f"secure/{name}.tar.gpg", enc)
            writer.drop_file(f"secure/{name}.tar")
        else:
            writer.put_file(f"secure/{name}.tar", plain_tar)
            writer.drop_file(f"secure/{name}.tar.gpg")
    except (OSError, crypto.CryptoError) as exc:
        ctx.events.warning(_("{what}: not saved ({error})").format(what=name, error=exc))
        return False
    finally:
        plain_tar.unlink(missing_ok=True)
    manifest.setdefault("secure", {})[name] = {"encrypted": mode == "encrypt" and not writer.encrypts_everything}
    return True


# ---------------------------------------------------------------- keys and passwords


class SecretsModule(Module):
    id = "secrets"
    export_order = 30
    restore_order = 60

    def title(self) -> str:
        return _("Keys, keyrings and saved passwords")

    def description(self) -> str:
        return _(
            "SSH and GPG keys, the KDE Wallet or the GNOME Keyring, Git and GitHub credentials. "
            "They are encrypted with a password of your choice."
        )

    def export_inventory(self, ctx: RunContext, sizes_wanted: bool) -> Section | None:
        section = self.section()
        present = [k for k in SECRETS if os.path.lexists(ctx.source_root / k)]
        measured = sizes(ctx.source_root / k for k in present) if sizes_wanted else {}
        for k in present:
            section.add(Item(k, f"{_label(k)} (~/{k})", measured.get(ctx.source_root / k)))
        return section if section.items else None

    def export_estimate(self, ctx: RunContext, items: list[str], writer: CopyWriter) -> int | None:
        return sum(sizes(ctx.source_root / i for i in items).values())

    def export_run(self, ctx: RunContext, items: list[str], writer: CopyWriter, manifest: dict[str, Any]) -> None:
        mode = secrets_mode(ctx, writer)
        if mode == "skip":
            ctx.events.info(_("Left out of this copy: the previous copy of the keys stays valid"))
            return
        roots = [i for i in items if os.path.lexists(ctx.source_root / i)]
        if not roots:
            return
        excludes = ctx.kb.excludes("secrets")
        labels = [{"id": r, "label": f"{_label(r)} (~/{r})"} for r in roots]
        if writer.encrypts_everything:
            res = writer.put_tree(self.id, ctx.source_root, roots, excludes, on_progress=progress(ctx))
            report_tree(ctx, self.title(), res)
            if res.ok:
                record(manifest, self.id, roots, labels, storage="tree")
            return
        archive = ctx.user_tmp("secure") / "secrets.tar"
        _tar(ctx.source_root, roots, archive, Matcher(excludes))
        if save_secure(ctx, writer, manifest, "secrets", archive):
            writer.drop_tree(self.id)
            record(manifest, self.id, roots, labels, storage="secure")
            ctx.events.ok(
                _("Keys and passwords (encrypted)") if mode == "encrypt" else _("Keys and passwords (not encrypted)")
            )

    def restore_inventory(self, ctx: RunContext, copy: CopyReader) -> Section | None:
        info = copy.categories().get(self.id)
        if not info:
            return None
        section = self.section()
        locked = (
            info.get("storage") == "secure"
            and (copy.manifest.get("secure") or {}).get("secrets", {}).get("encrypted")
            and not ctx.state.get("password")
        )
        for entry in info.get("items") or []:
            section.add(
                Item(
                    entry["id"],
                    entry.get("label", entry["id"]),
                    None,
                    Default.INFO if locked else Default.ON,
                    _("Encrypted: type the copy password to restore it.") if locked else "",
                )
            )
        return section

    def restore_run(self, ctx: RunContext, items: list[str], copy: CopyReader) -> None:
        info = copy.categories().get(self.id) or {}
        if not ctx.dry_run:
            stop_desktop_services(ctx)
        if info.get("storage") != "secure":
            res = copy.get_tree(
                self.id, items, ctx.home, ctx.own_excludes(), ctx.backup_dir, ctx.dry_run, progress(ctx)
            )
            report_tree(ctx, self.title(), res, restore=True)
        else:
            archive = open_secure(ctx, copy, "secrets")
            if archive is None:
                ctx.events.warning(_("Keys and passwords skipped: the copy password is missing or wrong"))
                return
            if ctx.dry_run:
                ctx.events.ok(
                    _("Keys and passwords: the password is right, {n} items would be restored").format(n=len(items))
                )
                return
            stage = Path(ctx.paths.staging) / f"secrets-{ctx.stamp}"
            stage.mkdir(parents=True, exist_ok=True)
            os.chmod(stage, 0o700)
            try:
                _extract(archive, stage, items)
                res = merge_tree(stage, ctx.home, items, backup_dir=ctx.backup_dir, move=True)
                report_tree(ctx, self.title(), res, restore=True)
            finally:
                shutil.rmtree(stage, ignore_errors=True)
                if archive.parent == ctx.tmp / "secure":
                    archive.unlink(missing_ok=True)
        for k in (".ssh", ".gnupg"):
            p = ctx.home / k
            if p.is_dir() and not ctx.dry_run:
                os.chmod(p, 0o700)
        if not ctx.dry_run:
            ctx.events.manual(
                _(
                    "At the first login use the same password as on the old system: the keyring unlocks "
                    "by itself and browsers find their saved passwords again."
                )
            )


# ---------------------------------------------------------------- system data


def _bluetooth_adapter(ctx: RunContext) -> str:
    if not ctx.runner.which("bluetoothctl"):
        return ""
    res = ctx.runner.query(["bluetoothctl", "list"], timeout=5)
    for line in res.lines():
        parts = line.split()
        if len(parts) > 1 and parts[0] == "Controller":
            return parts[1].upper()
    return ""


def machine_fingerprint() -> str:
    """A digest of /etc/machine-id: tells whether a copy comes from this very installation."""
    mid = read_text("/etc/machine-id").strip()
    return hashlib.sha256(mid.encode()).hexdigest()[:16] if mid else ""


def hardware_ids(net: Path = Path("/sys/class/net")) -> list[str]:
    """Digests of the factory addresses of the network cards: they stay when the system is reinstalled.

    Virtual interfaces have no ``device`` link; an address chosen by software (random Wi-Fi
    addresses) has an assign type other than 0 and says nothing about the computer.
    """
    out = []
    for iface in sorted(net.glob("*")) if net.is_dir() else []:
        if not (iface / "device").exists() or read_text(iface / "addr_assign_type").strip() != "0":
            continue
        mac = read_text(iface / "address").strip().lower()
        if mac and mac != "00:00:00:00:00:00":
            out.append(hashlib.sha256(mac.encode()).hexdigest()[:16])
    return out


def same_computer(info: dict[str, Any], bluetooth_here: str = "", net: Path = Path("/sys/class/net")) -> bool:
    """Whether the copy comes from this computer: the same installation, or the same hardware reinstalled.

    The identity of a computer (Tailscale, SSH server) moved to another computer that is still on
    makes two devices with one identity: Tailscale then sends the replies to only one of them.
    """
    if info.get("machine") and info.get("machine") == machine_fingerprint():
        return True
    if set(info.get("hardware") or []) & set(hardware_ids(net)):
        return True
    old_bt = (info.get("bluetooth_adapter") or "").upper()
    return bool(old_bt) and old_bt == bluetooth_here.upper()


class SystemDataModule(Module):
    id = "network"
    group = Group.SYSTEM
    export_order = 40
    restore_order = 65

    def title(self) -> str:
        return _("Network, Bluetooth, printers and computer identity")

    def description(self) -> str:
        return _(
            "Wi-Fi and VPN connections, paired Bluetooth devices, the SSH and Tailscale identity of the computer, "
            "printers. Reading them needs the administrator password."
        )

    def export_inventory(self, ctx: RunContext, sizes_wanted: bool) -> Section | None:
        section = self.section()
        r = ctx.runner
        if Path("/etc/NetworkManager").is_dir() and r.which("nmcli"):
            kinds = r.query(["nmcli", "-t", "-f", "TYPE", "connection", "show"]).lines()
            n = sum(1 for k in kinds if k not in ("loopback", "bridge", "tun"))
            section.add(
                Item(
                    "wifi",
                    _("Saved network connections ({n}: Wi-Fi, VPN, wired)").format(n=n),
                    None,
                    note=_("With the Wi-Fi passwords and the VPN settings."),
                )
            )
        adapter = _bluetooth_adapter(ctx)
        if adapter:
            section.add(
                Item(
                    "bluetooth",
                    _("Paired Bluetooth devices"),
                    None,
                    note=_("Works on the same computer: headphones and controllers stay paired."),
                )
            )
        if list(Path("/etc/ssh").glob("ssh_host_*_key.pub")):
            from distrohopper.system.services import unit_files

            units = unit_files(r)
            on = units.get("sshd.service") == "enabled" or units.get("ssh.service") == "enabled"
            section.add(
                Item(
                    "sshhost",
                    _("SSH identity of this computer"),
                    None,
                    Default.ON if on else Default.OFF,
                    _("Whoever connects to this computer by SSH will not see the 'identity changed' warning."),
                )
            )
        if Path("/var/lib/tailscale").exists():
            section.add(
                Item(
                    "tailscale",
                    _("Tailscale identity of the computer"),
                    None,
                    note=_("The computer keeps its name and address in your Tailscale network."),
                )
            )
        if r.which("lpstat"):
            n = sum(1 for line in r.query(["lpstat", "-v"]).lines() if line.startswith("device for"))
            if n:
                section.add(
                    Item(
                        "printers",
                        _("Configured printers ({n})").format(n=n),
                        None,
                        note=_("CUPS settings and PPD drivers."),
                    )
                )
        if Path("/var/lib/iwd").is_dir() and not Path("/etc/NetworkManager").is_dir():
            section.add(Item("iwd", _("Wi-Fi networks of iwd"), None))
        if Path("/etc/wireguard").exists():
            section.add(Item("wireguard", _("WireGuard tunnels (/etc/wireguard)"), None))
        return section if section.items else None

    def export_run(self, ctx: RunContext, items: list[str], writer: CopyWriter, manifest: dict[str, Any]) -> None:
        if secrets_mode(ctx, writer) == "skip":
            ctx.events.info(_("Left out of this copy: the previous copy of these data stays valid"))
            return
        unreadable = ctx.state.get("etc_unreadable") or []
        folder = ctx.user_tmp("system")
        dest = folder / "system.tar"
        res = ctx.admin(
            "system.collect",
            _("Reading network connections and system files"),
            items=items,
            etc=unreadable,
            dest=str(dest),
        )
        if res is None or not dest.is_file():
            ctx.events.warning(_("Network and system data were not saved"))
            return
        if not save_secure(ctx, writer, manifest, "system", dest):
            return
        vpn = []
        if ctx.runner.which("nmcli"):
            for line in ctx.runner.query(["nmcli", "-t", "-f", "TYPE,NAME", "connection", "show"]).lines():
                kind, _sep, name = line.partition(":")
                if kind == "vpn":
                    svc = ctx.runner.query(["nmcli", "-g", "vpn.service-type", "connection", "show", name]).out.strip()
                    if svc:
                        vpn.append(svc.rsplit(".", 1)[-1])
        record(
            manifest,
            self.id,
            [],
            [{"id": i, "label": i} for i in items],
            storage="secure",
            bluetooth_adapter=_bluetooth_adapter(ctx),
            vpn_types=sorted(set(vpn)),
            etc_files=res.get("members", []),
            machine=machine_fingerprint(),
            hardware=hardware_ids(),
        )
        ctx.events.ok(self.title())

    def restore_inventory(self, ctx: RunContext, copy: CopyReader) -> Section | None:
        info = copy.categories().get(self.id)
        if not info:
            return None
        section = self.section()
        encrypted = (copy.manifest.get("secure") or {}).get("system", {}).get("encrypted")
        locked = encrypted and not ctx.state.get("password")
        here = _bluetooth_adapter(ctx)
        labels = {
            "wifi": (
                _("Network connections (Wi-Fi, VPN, wired)"),
                _("Connections with the same name that already exist here are left alone."),
            ),
            "sshhost": (_("SSH identity of the computer"), _("The SSH server keys become those of before.")),
            "tailscale": (
                _("Tailscale identity of the computer"),
                _("Needs tailscale installed: the computer comes back with the same name and address."),
            ),
            "printers": (_("Printers"), _("Needs CUPS installed.")),
            "iwd": (_("Wi-Fi networks of iwd"), _("Only if this system uses iwd without NetworkManager.")),
            "wireguard": (_("WireGuard tunnels"), ""),
        }
        for entry in info.get("items") or []:
            item_id = entry["id"]
            if item_id == "bluetooth":
                if here and here == (info.get("bluetooth_adapter") or "").upper():
                    section.add(
                        Item(
                            "bluetooth",
                            _("Paired Bluetooth devices"),
                            None,
                            Default.INFO if locked else Default.ON,
                            _("Same Bluetooth adapter: devices stay paired."),
                        )
                    )
                else:
                    section.add(
                        Item(
                            "bluetooth-info",
                            _("Bluetooth devices: pair them again"),
                            None,
                            Default.INFO,
                            _("The Bluetooth adapter is different (or off): pairings cannot move to it."),
                        )
                    )
                continue
            label, note = labels.get(item_id, (item_id, ""))
            default = Default.ON
            if item_id in ("tailscale", "sshhost") and not same_computer(info, here):
                # Two computers with one identity: Tailscale answers only one of them (DNS included).
                default = Default.OFF
                note = {
                    "tailscale": _(
                        "The copy comes from another computer: with the same identity, the two computers "
                        "take each other's connection, and the names of the network (MagicDNS) stop "
                        "resolving. Choose it only if the old computer no longer uses Tailscale."
                    ),
                    "sshhost": _(
                        "The copy comes from another computer: choose it only if this one replaces it, "
                        "otherwise the two would have the same SSH identity."
                    ),
                }[item_id]
            if locked:
                default = Default.INFO
                note = _("Encrypted: type the copy password to restore it.")
            section.add(Item(item_id, label, None, default, note))
        return section

    def restore_run(self, ctx: RunContext, items: list[str], copy: CopyReader) -> None:
        archive = open_secure(ctx, copy, "system")
        if archive is None:
            ctx.events.warning(_("Network and system data skipped: the copy password is missing or wrong"))
            return
        if ctx.dry_run:
            ctx.events.ok(_("Network and system data: {n} items would be restored").format(n=len(items)))
            return
        stage = ctx.user_tmp("system-restore")
        _extract(archive, stage)
        ctx.state["system_stage"] = stage
        info = copy.categories().get(self.id) or {}
        other_machine = info.get("machine") != machine_fingerprint()
        ops = {
            "wifi": ("network.restore", _("Network connections"), {"strip_hardware": other_machine}),
            "bluetooth": (
                "bluetooth.restore",
                _("Paired Bluetooth devices"),
                {"adapter": info.get("bluetooth_adapter", "")},
            ),
            "sshhost": ("ssh.host_keys", _("SSH identity of the computer"), {}),
            "tailscale": ("tailscale.restore", _("Tailscale identity of the computer"), {}),
            "printers": ("cups.restore", _("Printers"), {}),
            "iwd": ("iwd.restore", _("Wi-Fi networks of iwd"), {}),
            "wireguard": ("wireguard.restore", _("WireGuard tunnels"), {}),
        }
        for item in items:
            if item not in ops:
                continue
            op, title, extra = ops[item]
            result = ctx.admin(op, title, dir=str(stage), **extra)
            if result is None:
                continue
            if item == "wifi":
                added, skipped = result.get("added", []), result.get("skipped", [])
                ctx.events.ok(
                    _("Network connections: {added} added, {skipped} already here").format(
                        added=len(added), skipped=len(skipped)
                    )
                )
            else:
                ctx.events.ok(title)


MODULES = [SecretsModule(), SystemDataModule()]
