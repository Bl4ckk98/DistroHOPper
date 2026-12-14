"""Back up, preview, restore and verify: the operations the GUI and the CLI start.

Each operation takes a :class:`RunContext` (events, cancellation, helper) and
a request, emits steps and notices while it works, and records itself in
the history. Nothing here asks the user anything: the GUI and the CLI
collect every answer before starting.
"""

from __future__ import annotations

import fcntl
import os
import shlex
import shutil
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from distrohopper import APP_ID, APP_NAME, LEGACY_ID, __version__
from distrohopper.core import fmt, frozen
from distrohopper.core.events import Cancelled, Report
from distrohopper.core.files import write_atomic
from distrohopper.core.history import History, RunRecord
from distrohopper.core.i18n import _
from distrohopper.core.model import Inventory, Plan, Section
from distrohopper.core.settings import Job, JobStore, Retention
from distrohopper.engine.context import RunContext
from distrohopper.modules import by_id, export_modules, restore_modules
from distrohopper.modules.lists import export_lists
from distrohopper.modules.session import restart_plasma
from distrohopper.snapshot import btrfs
from distrohopper.storage import FoundCopy, choose_backend, open_reader
from distrohopper.storage import crypto as gpg
from distrohopper.storage.base import CopyReader, CopyWriter, copy_name, new_manifest
from distrohopper.storage.mirror import MirrorWriter
from distrohopper.storage.restic import ResticError, ResticWriter
from distrohopper.storage.restic_bin import find as find_restic
from distrohopper.storage.target import Target, test_ssh, with_password
from distrohopper.system.disks import FAT_FS, fs_type
from distrohopper.system.info import desktop_name


class RunError(Exception):
    """A problem that stops the operation, with a message for the user."""


class Busy(RunError):
    pass


@dataclass
class Outcome:
    status: str  # ok, warning, error, cancelled, postponed
    report: Report
    record: RunRecord | None = None
    message: str = ""
    details: dict[str, Any] = field(default_factory=dict)


class _Lock:
    def __init__(self, path: Path):
        self.path = path
        self.fh: Any = None

    def __enter__(self) -> _Lock:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fh = open(self.path, "w")
        try:
            fcntl.flock(self.fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.fh.close()
            raise Busy(
                _("Another copy or restore is running (maybe the scheduled copy). Try again when it ends.")
            ) from exc
        return self

    def __exit__(self, *exc: object) -> None:
        if self.fh:
            fcntl.flock(self.fh, fcntl.LOCK_UN)
            self.fh.close()


def _guarded(ctx: RunContext, title: str, fn: Callable[[], None]) -> None:
    """Run one step; a failure becomes an error notice and the run goes on."""
    try:
        fn()
    except Cancelled:
        raise
    except Exception as exc:  # one broken category must not stop the others
        import traceback

        ctx.events.log(traceback.format_exc())
        ctx.events.error(
            _("{what}: stopped by an unexpected problem ({error}). The other sections go on.").format(
                what=title, error=f"{exc.__class__.__name__}: {exc}"
            )
        )


def restic_for(ctx: RunContext, extra: list[Path] | None = None) -> str | None:
    return find_restic(ctx.runner, ctx.paths, ctx.settings.restic_path, extra)


# ---------------------------------------------------------------- inventory


def export_inventory(
    ctx: RunContext, sizes: bool = True, on_section: Callable[[Section], None] | None = None
) -> Inventory:
    inv = Inventory(
        "export", info={"host": ctx.system.host, "distro": ctx.system.distro_name, "desktop": ctx.system.desktop}
    )
    for module in export_modules():
        ctx.events.check_cancel()
        try:
            section = module.export_inventory(ctx, sizes)
        except Cancelled:
            raise
        except Exception as exc:
            ctx.events.log(f"inventory {module.id}: {exc!r}")
            continue
        if section is not None and section.items:
            inv.sections.append(section)
            if on_section:
                on_section(section)
    return inv


def restore_inventory(
    ctx: RunContext, copy: CopyReader, on_section: Callable[[Section], None] | None = None
) -> Inventory:
    ctx.bind_reader(copy)
    src = copy.manifest.get("source") or {}
    inv = Inventory(
        "restore",
        info={
            "host": src.get("host", "?"),
            "source": src.get("distro_name", "?"),
            "updated": str(copy.manifest.get("updated", "")),
            "destination": ctx.system.distro_name,
            "backend": copy.backend,
        },
    )
    if src.get("distro_id") != ctx.system.distro_id:
        inv.notices.append(
            _("The copy comes from {old}: package names are translated for {new}.").format(
                old=src.get("distro_name", "?"), new=ctx.system.distro_name
            )
        )
    old_desktop, new_desktop = desktop_name(src.get("desktop", "")), desktop_name(ctx.system.desktop)
    if old_desktop and new_desktop and old_desktop != new_desktop:
        inv.notices.append(
            _(
                "The copy comes from {old}, this system uses {new}. The settings of {old} are restored too, "
                "but they apply only after you install {old} and choose it on the login screen."
            ).format(old=old_desktop, new=new_desktop)
        )
    old_ver, new_ver = src.get("desktop_version", ""), ctx.system.desktop_version
    if (
        "KDE" in src.get("desktop", "").upper()
        and ctx.system.is_kde
        and old_ver
        and new_ver
        and _older(new_ver, old_ver)
    ):
        inv.notices.append(
            _("This Plasma ({new}) is older than the one of the copy ({old}): some settings may not be read.").format(
                new=new_ver, old=old_ver
            )
        )
    ctx.copy = copy
    for module in restore_modules():
        ctx.events.check_cancel()
        try:
            section = module.restore_inventory(ctx, copy)
        except Cancelled:
            raise
        except Exception as exc:
            ctx.events.log(f"inventory {module.id}: {exc!r}")
            continue
        if section is not None and section.items:
            inv.sections.append(section)
            if on_section:
                on_section(section)
    return inv


def _older(a: str, b: str) -> bool:
    def key(v: str) -> list[int]:
        return [int(x) for x in v.split(".") if x.isdigit()]

    return key(a) < key(b)


# ---------------------------------------------------------------- export


@dataclass
class ExportRequest:
    target: Target
    plan: Plan
    backend: str = "auto"
    password: str = ""  # restic repository password; in a mirror, the password of keys and system data
    secrets: str = "encrypt"  # encrypt, plain, skip
    snapshot: str = "auto"  # auto, always, never
    retention: Retention = field(default_factory=Retention)
    keep_versions: int = 3
    inventory: Inventory | None = None
    job_id: str = ""
    overwrite_other_system: bool = False
    writer: CopyWriter | None = None  # an already connected destination (direct transfer to another computer)


def _writer(ctx: RunContext, req: ExportRequest, backend: str, copy_dir: str, extra_excludes: list[str]) -> CopyWriter:
    if backend == "restic":
        binary = restic_for(ctx)
        if not binary:
            raise RunError(
                _("restic is needed for this destination: install it from the settings or from your distribution.")
            )
        if not req.password:
            raise RunError(_("A restic copy needs a password."))
        return ResticWriter(
            req.target,
            copy_dir,
            ctx.runner,
            binary,
            req.password,
            ctx.paths.staging,
            ctx.system.host,
            req.retention,
            extra_excludes,
        )
    if not ctx.runner.which("rsync"):
        raise RunError(_("rsync is needed for a mirror copy: install it, or choose an encrypted repository (restic)."))
    return MirrorWriter(req.target, copy_dir, ctx.runner, req.keep_versions, extra_excludes)


def _inside_home_excludes(ctx: RunContext, path: str) -> list[str]:
    out = []
    for base in {ctx.system.home, ctx.system.home_real}:
        real = os.path.realpath(path)
        if real.startswith(base.rstrip("/") + "/"):
            out.append("/" + os.path.relpath(real, base) + "/")
    return out


def _snapshot(ctx: RunContext, req: ExportRequest) -> btrfs.SnapshotPlan | None:
    if req.snapshot == "never":
        return None
    p = btrfs.plan(ctx.runner, ctx.home)
    if p is None:
        if req.snapshot == "always":
            ctx.events.warning(_("The home is not on btrfs: the copy reads the files directly"))
        return None
    if p.unprivileged:
        if btrfs.create_unprivileged(ctx.runner, p):
            return p
    elif req.snapshot == "always" or (
        req.snapshot == "auto" and not ctx.unattended and req.plan.has_category("network")
    ):
        res = ctx.admin("btrfs.snapshot", _("Frozen picture of the home (btrfs snapshot)"), subvolume=str(p.subvolume))
        if res is not None and p.home_inside.is_dir():
            ctx.state["snapshot_privileged"] = True
            return p
    if req.snapshot == "always":
        ctx.events.warning(_("The btrfs snapshot could not be made: the copy reads the files directly"))
    return None


def _drop_snapshot(ctx: RunContext, p: btrfs.SnapshotPlan) -> None:
    ok = btrfs.delete_unprivileged(ctx.runner, p) if not ctx.state.get("snapshot_privileged") else False
    if not ok:
        ok = ctx.admin("btrfs.delete", _("Removing the snapshot of the home"), subvolume=str(p.subvolume)) is not None
    if not ok:
        ctx.events.warning(
            _("The snapshot {path} was not removed: delete it with 'btrfs subvolume delete'").format(path=p.snapshot)
        )


def saved_ssh_login(ctx: RunContext, target: Target, job_id: str) -> Target:
    """The target of a saved job, logging in with the SSH password kept for it, if any."""
    if not target.remote or target.ssh_program or not job_id:
        return target
    from distrohopper.core.keyring import PasswordStore, ssh_key

    saved = PasswordStore(ctx.paths, ctx.runner).get(ssh_key(job_id))
    return with_password(target, saved) if saved else target


def run_export(ctx: RunContext, req: ExportRequest) -> Outcome:
    if req.job_id:
        req.target = saved_ssh_login(ctx, req.target, req.job_id)
    history = History(ctx.paths)
    record = history.start("backup", _("Copy of {host}").format(host=ctx.system.host), str(req.target), req.job_id)
    _log_to(ctx, Path(record.log))
    status, message = "ok", ""
    details: dict[str, Any] = {}
    try:
        with _Lock(ctx.paths.lock):
            try:
                _snapshot_plan, details = _do_export(ctx, req)
            finally:
                active = ctx.state.pop("active_snapshot", None)
                if active is not None:
                    # Cleanup must run even after cancellation, before releasing the lock.
                    cancelled = ctx.runner.cancel
                    ctx.runner.cancel = threading.Event()
                    try:
                        _drop_snapshot(ctx, active)
                    finally:
                        ctx.runner.cancel = cancelled
                        ctx.source_root = ctx.home
    except Cancelled:
        status, message = "cancelled", _("Stopped: what was copied so far stays, the rest is missing.")
    except (RunError, ResticError, OSError) as exc:
        status, message = "error", str(exc)
        ctx.events.error(message)
    finally:
        ctx.helper.close()
    if status == "ok":
        status = ctx.events.report.status
        if details.get("postponed"):
            status, message = "postponed", details["postponed"]
    history.finish(record, status, ctx.events.report, **details)
    if req.job_id and status != "postponed":
        jobs = JobStore(ctx.paths)
        job = jobs.get(req.job_id)
        if job:
            job.last_run, job.last_status = time.time(), status
            jobs.save(job)
    return Outcome(status, ctx.events.report, record, message, details)


def _do_export(ctx: RunContext, req: ExportRequest) -> tuple[btrfs.SnapshotPlan | None, dict[str, Any]]:
    ev = ctx.events
    target = req.target
    details: dict[str, Any] = {}
    with ev.step("prepare", _("Preparing the destination")):
        if req.writer is not None:
            writer = req.writer
            previous = writer.open()
            backend = "network"
            ctx.state["skip_secrets"] = req.secrets == "skip"
            details.update({"backend": backend, "copy": writer.target.display.lstrip("/")})
            ev.ok(_("Sending to {host}").format(host=details["copy"]))
        elif target.remote:
            ok, reason = test_ssh(ctx.runner, target)
            if not ok:
                if ctx.unattended:
                    details["postponed"] = _("The server {host} is not reachable: copy postponed.").format(
                        host=target.host
                    )
                    return None, details
                raise RunError(ssh_problem(reason, target))
        else:
            if not os.path.isdir(target.path):
                if ctx.unattended:
                    details["postponed"] = _("The destination disk ({path}) is not connected: copy postponed.").format(
                        path=target.path
                    )
                    return None, details
                raise RunError(_("The destination folder does not exist: {path}").format(path=target.path))
            if fs_type(ctx.runner, target.path) in FAT_FS:
                raise RunError(
                    _("The disk is formatted FAT32 and cannot hold files over 4 GB. Use ext4, btrfs, NTFS or exFAT.")
                )
        if req.writer is None:
            restic_ok = restic_for(ctx) is not None
            backend = choose_backend(req.backend, target, ctx.runner, restic_ok)
            copy_dir = copy_name(ctx.system.host)
            excludes = [] if target.remote else _inside_home_excludes(ctx, target.path)
            ctx.state["skip_secrets"] = req.secrets == "skip"
            if req.secrets == "encrypt" and backend == "mirror":
                if not req.password:
                    raise RunError(
                        _("Choose a password to encrypt keys and passwords, or save them without encryption.")
                    )
                ctx.state["password"] = req.password
            writer = _writer(ctx, req, backend, copy_dir, excludes)
            previous = writer.open()
            if (
                previous
                and (previous.get("source") or {}).get("distro_id") not in (None, ctx.system.distro_id)
                and not req.overwrite_other_system
            ):
                if ctx.unattended:
                    details["postponed"] = _(
                        "The destination holds the copy of another system: open the program to decide."
                    )
                    return None, details
                copy_dir = f"{copy_dir}-{ctx.stamp}"
                writer = _writer(ctx, req, backend, copy_dir, excludes)
                previous = writer.open()
                ev.info(
                    _("The destination holds the copy of another system: this one goes to {name}").format(name=copy_dir)
                )
            details.update({"backend": backend, "copy": f"{target.display.rstrip('/')}/{copy_dir}"})
            ev.ok(
                _("Destination: {where} ({kind})").format(
                    where=details["copy"], kind=_("encrypted repository") if backend == "restic" else _("mirror copy")
                )
            )

    inventory = req.inventory
    if inventory is None:
        with ev.step("inventory", _("Looking at what there is to copy")):
            inventory = export_inventory(ctx, sizes=False)
    ctx.state["export_inventory"] = inventory
    plan = req.plan
    ctx.state["plan"] = plan
    modules = [m for m in export_modules() if plan.has_category(m.id)]

    with ev.step("space", _("Checking the space")):
        total = 0
        for m in modules:
            ev.check_cancel()
            n = m.export_estimate(ctx, plan.items(m.id), writer) or 0
            total += n
        free = writer.free_space()
        details["estimate"] = total
        if free is not None:
            details["free"] = free
            if total > free and backend == "mirror":
                raise RunError(
                    _(
                        "Not enough space: {need} needed, {free} free. Free some space, choose another disk "
                        "or leave something out (games or large folders, for example)."
                    ).format(need=fmt.size(total), free=fmt.size(free))
                )
            if total > free:
                ev.warning(
                    _(
                        "Up to {need} to write and {free} free: the repository stores only new data, so it may fit."
                    ).format(need=fmt.size(total), free=fmt.size(free))
                )
        ev.ok(
            _("To write: {need}").format(need=fmt.size(total))
            + (_(", free: {free}").format(free=fmt.size(free)) if free is not None else "")
        )

    snapshot = None
    if any(m.id != "containers" for m in modules):
        with ev.step("snapshot", _("Freezing the home")):
            snapshot = _snapshot(ctx, req)
            if snapshot is not None:
                ctx.state["active_snapshot"] = snapshot
                ctx.source_root = snapshot.home_inside
                ev.ok(_("The copy reads a frozen picture of the home: apps can stay open"))
            else:
                ev.info(_("The copy reads the files directly: close browsers and mail apps for a consistent copy"))

    manifest = previous or new_manifest(ctx.system.to_dict(), backend)
    from distrohopper.modules.secure import machine_fingerprint

    manifest.update(
        {
            "program": __version__,
            "backend": backend,
            "updated": time.time(),
            "source": {**ctx.system.to_dict(), "machine": machine_fingerprint()},
        }
    )
    export_lists(ctx, writer)
    for m in modules:
        ev.check_cancel()
        with ev.step(m.id, m.title()):
            _guarded(ctx, m.title(), lambda m=m: m.export_run(ctx, plan.items(m.id), writer, manifest))

    with ev.step("finish", _("Saving the summary")):
        if backend == "mirror" and not target.remote:
            _write_readme(Path(target.path) / copy_dir, ctx)
        writer.commit(manifest)
        if not target.remote and req.writer is None:
            _save_program(ctx, target, copy_dir)
        ev.ok(_("Copy complete: {where}").format(where=details["copy"]))
        ev.manual(_("The copy holds personal data, including logins saved by programs: keep the disk in a safe place."))
    return snapshot, details


def _save_program(ctx: RunContext, target: Target, copy_dir: str) -> None:
    """Keep the portable executable beside local copies for an offline restore."""
    if not getattr(sys, "frozen", False):
        return
    folder = Path(target.path) / f"{copy_dir}.program"
    folder.mkdir(parents=True, exist_ok=True)
    programs = [(Path(frozen.executable()), folder / APP_ID)]
    binary = restic_for(ctx)
    if binary:
        programs.append((Path(binary), folder / "restic"))
    for source, dest in programs:
        if source.resolve() == dest.resolve():
            continue
        if (
            dest.exists()
            and source.stat().st_size == dest.stat().st_size
            and source.stat().st_mtime_ns == dest.stat().st_mtime_ns
        ):
            continue
        partial = dest.with_name(dest.name + ".partial")
        shutil.copy2(source, partial)
        partial.chmod(0o755)
        os.replace(partial, dest)


def _write_readme(folder: Path, ctx: RunContext) -> None:
    text = _(
        "Copy made by {app} {version} on {host} ({distro}).\n"
        "Last update: {date}.\n\n"
        "To restore it on the new system, open {app}, choose Restore and pick this disk.\n"
        "The preview shows what will happen without changing anything.\n\n"
        "Contents:\n"
        "  lists/     installed apps and packages, services, personal files of /etc\n"
        "  data/      files from the home, by section, with their paths\n"
        "  secure/    keys, passwords and system data (encrypted if you chose a password)\n"
        "  versions/  files changed or deleted since the previous copies\n\n"
        "This copy holds personal data: keep the disk in a safe place.\n"
    ).format(
        app=APP_NAME,
        version=__version__,
        host=ctx.system.host,
        distro=ctx.system.distro_name,
        date=fmt.date_time(time.time()),
    )
    try:
        write_atomic(folder / "README.txt", text)
    except OSError:
        pass


def ssh_problem(reason: str, target: Target) -> str:
    auth = (
        _("Could not log in to {host}: check the user and the password.")
        if target.ssh_program
        else _(
            "Could not log in to {host} with an SSH key. Type the password, or set up a key "
            "(ssh-copy-id {args}) and try again."
        )
    )
    return {
        "auth": auth.format(host=target.ssh_host, args=target.ssh_copy_id),
        "hostkey": _(
            "{host} does not match the identity this computer knew for it: if it was reinstalled, "
            "remove the old one with ssh-keygen -R {known} and try again."
        ).format(host=target.host, known=shlex.quote(f"[{target.host}]:{target.port}" if target.port else target.host)),
        "unreachable": _(
            "The server {host} does not answer. Check the address, the port and that it is switched on."
        ).format(host=target.host),
        "no-ssh": _("The ssh program is not installed."),
    }.get(reason, _("The folder {path} on {host} cannot be written.").format(path=target.path, host=target.host))


# ---------------------------------------------------------------- restore


class PasswordNeeded(RunError):
    pass


def open_copy(ctx: RunContext, found: FoundCopy, password: str = "", version_id: str = "") -> CopyReader:
    """Open a copy and read its lists. Raises PasswordNeeded for a locked restic copy."""
    restic = (
        restic_for(ctx, [Path(found.target.path) / f"{found.copy_dir}.program" / "restic"])
        if not found.target.remote
        else restic_for(ctx)
    )
    try:
        reader = open_reader(found, ctx.runner, restic, ctx.paths.staging)
    except FileNotFoundError as exc:
        raise RunError(_("restic is needed to open this copy: install it from the settings.")) from exc
    except ValueError as exc:
        raise RunError(str(exc)) from exc
    if reader.needs_password:
        if not password or not reader.unlock(password):
            raise PasswordNeeded(
                _("The password is wrong.") if password else _("This copy is protected by a password.")
            )
        ctx.state["password"] = password
    if version_id:
        reader.select_version(version_id)
    staging = ctx.paths.staging / f"open-{ctx.stamp}"
    staging.mkdir(parents=True, exist_ok=True)
    os.chmod(staging, 0o700)
    reader.load(staging)
    if reader.encrypted_parts() and password and not reader.needs_password:
        part = reader.secure / f"{reader.encrypted_parts()[0]}.tar.gpg"
        if part.is_file() and gpg.check_password(part, password):
            ctx.state["password"] = password
        else:
            raise PasswordNeeded(_("The password is wrong."))
    ctx.copy = reader
    return reader


def check_copy_password(ctx: RunContext, reader: CopyReader, password: str) -> bool:
    parts = reader.encrypted_parts()
    if not parts:
        return True
    part = reader.secure / f"{parts[0]}.tar.gpg"
    if part.is_file() and gpg.check_password(part, password):
        ctx.state["password"] = password
        return True
    return False


def run_restore(ctx: RunContext, copy: CopyReader, plan: Plan, job_title: str = "") -> Outcome:
    preview = ctx.dry_run
    history = History(ctx.paths)
    src = copy.manifest.get("source") or {}
    title = (_("Preview of the restore of {host}") if preview else _("Restore of {host}")).format(
        host=src.get("host", "?")
    )
    record = history.start("preview" if preview else "restore", job_title or title, getattr(copy.target, "display", ""))
    _log_to(ctx, Path(record.log))
    ctx.bind_reader(copy)
    ctx.state["plan"] = plan
    status, message = "ok", ""
    try:
        with _Lock(ctx.paths.lock):
            for module in restore_modules():
                if not plan.has_category(module.id):
                    continue
                ctx.events.check_cancel()
                with ctx.events.step(module.id, module.title()):
                    _guarded(
                        ctx, module.title(), lambda module=module: module.restore_run(ctx, plan.items(module.id), copy)
                    )
            if not preview:
                _after_restore(ctx, plan)
    except Cancelled:
        status, message = "cancelled", _("Stopped: what was restored so far stays, the rest is not done.")
    except RunError as exc:
        status, message = "error", str(exc)
        ctx.events.error(message)
    finally:
        restart_plasma(ctx)
        ctx.helper.close()
    if status == "ok":
        status = ctx.events.report.status
    history.finish(record, status, ctx.events.report, replaced=str(ctx.backup_dir) if ctx.backup_dir.exists() else "")
    return Outcome(status, ctx.events.report, record, message, {"replaced": str(ctx.backup_dir)})


def _after_restore(ctx: RunContext, plan: Plan) -> None:
    wants = ctx.home / ".config/systemd/user/timers.target.wants"
    timers = (
        sorted(p.name for pre in (APP_ID, LEGACY_ID) for p in wants.glob(f"{pre}*.timer")) if wants.is_dir() else []
    )
    if timers:
        ctx.runner.run(["systemctl", "--user", "disable", *timers])
        ctx.events.manual(
            _(
                "The scheduled copy of the old system was not turned back on, so it does not overwrite the copy you "
                "just used. Turn it on from Schedule when you are happy with the new system."
            )
        )
    jobs = JobStore(ctx.paths)
    for job in jobs.all():
        if job.schedule != "off":
            job.schedule = "off"
            jobs.save(job)
    if plan.has_category("config"):
        ctx.events.manual(_("Log out and back in (or restart) to see the restored desktop and settings."))
        src = (ctx.copy.manifest.get("source") or {}) if ctx.copy else {}
        old_desktop, new_desktop = desktop_name(src.get("desktop", "")), desktop_name(ctx.system.desktop)
        if old_desktop and new_desktop and old_desktop != new_desktop:
            ctx.events.manual(
                _(
                    "Your {old} settings are in place: install {old} and choose it on the login screen to use them."
                ).format(old=old_desktop)
            )
        ctx.events.report.reboot_recommended = True
    if ctx.backup_dir.exists():
        ctx.events.info(_("The files that were replaced are kept in {path}").format(path=ctx.backup_dir))


# ---------------------------------------------------------------- undo and verify


def undo_restore(ctx: RunContext, record: RunRecord) -> Outcome:
    """Put back the home files that a restore replaced (not packages or system settings)."""
    from distrohopper.storage.merge import merge_tree

    saved = record.details.get("replaced")
    if not saved:
        raise RunError(_("The files replaced by this restore are no longer available."))
    folder = Path(saved).resolve()
    if (
        not folder.is_relative_to(ctx.paths.replaced.resolve())
        or folder == ctx.paths.replaced.resolve()
        or not folder.is_dir()
    ):
        raise RunError(_("The files replaced by this restore are no longer available."))
    history = History(ctx.paths)
    rec = history.start("restore", _("Undo of: {title}").format(title=record.title))
    _log_to(ctx, Path(rec.log))
    status, message = "ok", ""
    try:
        with _Lock(ctx.paths.lock), ctx.events.step("undo", _("Putting back the replaced files")):
            res = merge_tree(
                folder,
                ctx.home,
                None,
                backup_dir=ctx.backup_dir,
                move=True,
                on_progress=lambda _files, _size: ctx.events.check_cancel(),
            )
            if res.ok and not res.partial:
                shutil.rmtree(folder, ignore_errors=True)
                ctx.events.ok(_("{n} files put back").format(n=res.files))
            else:
                ctx.events.error(
                    _("Some files could not be put back. The remaining originals are kept in {path}.").format(
                        path=folder
                    )
                )
    except Cancelled:
        status = "cancelled"
    except (OSError, RunError) as exc:
        ctx.events.error(str(exc))
        message = str(exc)
    if status == "ok":
        status = ctx.events.report.status
    history.finish(rec, status, ctx.events.report)
    return Outcome(status, ctx.events.report, rec, message)


def verify_copy(ctx: RunContext, copy: CopyReader, read_percent: int = 5) -> Outcome:
    import stat

    if not 0 <= read_percent <= 100:
        raise RunError(_("The verification percentage must be between 0 and 100."))
    ctx.bind_reader(copy)
    history = History(ctx.paths)
    rec = history.start("verify", _("Check of the copy"), getattr(copy.target, "display", ""))
    _log_to(ctx, Path(rec.log))
    status, message = "ok", ""
    try:
        with _Lock(ctx.paths.lock), ctx.events.step("verify", _("Checking the copy")):
            if copy.backend == "restic":
                res = copy.restic.check(read_percent)
                if res.ok:
                    ctx.events.ok(_("The repository is intact ({n}% of the data read back)").format(n=read_percent))
                else:
                    ctx.events.error(
                        _("The repository has errors: {detail}").format(detail=(res.err or res.out).strip())
                    )
            elif copy.target.remote:
                root = copy.target.path.rstrip("/") + "/data"
                res = copy.target.ssh(
                    ctx.runner,
                    [
                        "find",
                        root,
                        "-type",
                        "f",
                        "-exec",
                        "sh",
                        "-c",
                        'for path do cat -- "$path" > /dev/null || exit 1; done',
                        "sh",
                        "{}",
                        "+",
                    ],
                    timeout=None,
                )
                if res.ok:
                    ctx.events.ok(_("All files of the remote copy can be read"))
                else:
                    ctx.events.error(_("The remote copy could not be read: {error}").format(error=res.err.strip()))
            else:
                root = Path(copy.target.path)
                if not (root / "manifest.json").is_file():
                    raise RunError(_("The copy is no longer available."))
                problems = files = 0
                for dirpath, _dirs, names in os.walk(root / "data"):
                    for name in names:
                        ctx.events.check_cancel()
                        path = Path(dirpath) / name
                        try:
                            if not stat.S_ISREG(path.lstat().st_mode):
                                continue
                            files += 1
                            with path.open("rb") as fh:
                                while fh.read(1 << 20):
                                    ctx.events.check_cancel()
                        except OSError:
                            problems += 1
                if problems:
                    ctx.events.error(
                        _("{n} files of the copy cannot be read: the disk may be damaged").format(n=problems)
                    )
                else:
                    ctx.events.ok(_("All {n} files of the copy can be read").format(n=files))
    except Cancelled:
        status = "cancelled"
    except (OSError, RunError) as exc:
        ctx.events.error(str(exc))
        message = str(exc)
    if status == "ok":
        status = ctx.events.report.status
    history.finish(rec, status, ctx.events.report)
    return Outcome(status, ctx.events.report, rec, message)


# ---------------------------------------------------------------- jobs


def request_from_job(job: Job, password: str, plan: Plan | None = None) -> ExportRequest:
    secrets = "encrypt"
    if job.schedule != "off" and job.secrets_in_scheduled == "skip":
        secrets = "skip"
    elif not job.encrypt_secrets:
        secrets = "plain"
    return ExportRequest(
        target=Target.parse(job.target),
        plan=plan or job.plan,
        backend=job.backend,
        password=password,
        secrets=secrets,
        snapshot=job.snapshot,
        retention=job.retention,
        job_id=job.id,
    )


def _log_to(ctx: RunContext, path: Path) -> None:
    """Copy every log line and notice of the run into its log file."""
    from distrohopper.core.events import LogLine, Notice, StepStarted

    path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(path, "a", encoding="utf-8")  # noqa: SIM115 - closed at exit of the process
    fh.write(f"{APP_NAME} {__version__}, {fmt.date_time(time.time())}, {ctx.system.distro_name}\n")

    def sink(ev: object) -> None:
        if isinstance(ev, LogLine):
            fh.write(ev.text + "\n")
        elif isinstance(ev, Notice):
            fh.write(f"  [{ev.level}] {ev.text}\n")
        elif isinstance(ev, StepStarted):
            fh.write(f"\n==> {ev.title}\n")
        else:
            return
        fh.flush()

    ctx.events.connect(sink)

    def close_log() -> None:
        if sink in ctx.events.sinks:
            ctx.events.sinks.remove(sink)
        fh.close()

    ctx.cleanup.append(close_log)


__all__ = [
    "Busy",
    "ExportRequest",
    "Outcome",
    "PasswordNeeded",
    "RunError",
    "by_id",
    "check_copy_password",
    "export_inventory",
    "open_copy",
    "request_from_job",
    "restic_for",
    "restore_inventory",
    "run_export",
    "run_restore",
    "undo_restore",
    "verify_copy",
]
