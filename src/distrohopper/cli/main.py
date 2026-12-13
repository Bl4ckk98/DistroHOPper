"""Command line: every operation of the program, for scripts, servers and scheduled copies.

Without arguments, on a desktop, the graphical interface opens.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import threading
from pathlib import Path
from typing import Any, ClassVar

from distrohopper import APP_NAME, __version__
from distrohopper.core import fmt, i18n
from distrohopper.core.events import (
    Emitter,
    Event,
    Level,
    LogLine,
    Notice,
    Payload,
    Progress,
    StepFinished,
    StepStarted,
)
from distrohopper.core.i18n import _
from distrohopper.core.model import Default, Inventory, Plan
from distrohopper.core.paths import AppPaths
from distrohopper.core.settings import Job, JobStore, Settings


def _isatty() -> bool:
    return sys.stdout.isatty()


class Printer:
    """Turns events into terminal lines (or JSON lines with --json)."""

    MARKS: ClassVar = {Level.OK: "✓", Level.WARNING: "!", Level.MANUAL: "→", Level.ERROR: "✗", Level.INFO: "·"}

    def __init__(self, as_json: bool, verbose: bool):
        self.as_json = as_json
        self.verbose = verbose
        self._progress_shown = False

    def __call__(self, ev: Event) -> None:
        if self.as_json:
            kind = type(ev).__name__
            data = ev.__dict__.copy() if not isinstance(ev, Payload) else {"kind": ev.kind}
            print(
                json.dumps(
                    {
                        "event": kind,
                        **{
                            k: str(v) if not isinstance(v, int | float | str | bool | type(None)) else v
                            for k, v in data.items()
                        },
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )
            return
        if isinstance(ev, Progress):
            if _isatty() and ev.fraction is not None:
                bar = "#" * int(ev.fraction * 30)
                line = f"\r  [{bar:<30}] {int(ev.fraction * 100):3d}%  {fmt.size(ev.done)} {fmt.rate(ev.rate)}"
                sys.stdout.write(line[:100].ljust(100))
                sys.stdout.flush()
                self._progress_shown = True
            return
        self._end_progress()
        if isinstance(ev, StepStarted):
            print(f"\n{ev.title}")
        elif isinstance(ev, Notice):
            print(f"  {self.MARKS.get(ev.level, '·')} {ev.text}")
        elif isinstance(ev, LogLine) and self.verbose:
            print(f"    {ev.text}")
        elif isinstance(ev, StepFinished):
            pass

    def _end_progress(self) -> None:
        if self._progress_shown:
            sys.stdout.write("\r" + " " * 100 + "\r")
            self._progress_shown = False


def _context(args: argparse.Namespace, dry_run: bool = False, unattended: bool = False):
    from distrohopper.engine.context import RunContext

    events = Emitter(cancel=threading.Event())
    events.connect(Printer(args.json, args.verbose))
    return RunContext.create(events=events, dry_run=dry_run, unattended=unattended)


def _password(args: argparse.Namespace, prompt: str, confirm: bool = False) -> str:
    if getattr(args, "password_file", None):
        return Path(args.password_file).read_text(encoding="utf-8").rstrip("\n")
    if getattr(args, "password_env", None):
        return os.environ.get(args.password_env, "")
    if not sys.stdin.isatty():
        return ""
    first = getpass.getpass(prompt + ": ")
    if confirm:
        if getpass.getpass(_("Repeat the password") + ": ") != first:
            raise SystemExit(_("The two passwords do not match."))
    return first


def _apply_selection(plan: Plan, inv: Inventory, select: list[str], exclude: list[str]) -> None:
    """--select cat or cat/item (replaces the default choice for that category); --exclude likewise."""
    if select:
        chosen_cats = {s.split("/", 1)[0] for s in select}
        for section in inv.sections:
            for item in section.selectable:
                wanted = section.id in chosen_cats and (
                    section.id in select
                    or f"{section.id}/{item.id}" in select
                    or not any(s.startswith(section.id + "/") for s in select)
                )
                plan.select(section.id, item.id, wanted)
    for e in exclude:
        cat, _sep, item = e.partition("/")
        section = inv.section(cat)
        if section is None:
            continue
        for it in section.selectable:
            if not item or it.id == item:
                plan.select(cat, it.id, False)
    # Two ways to install the same program: an item named with --select wins over its alternative.
    plan.settle(inv, prefer={s for s in select if "/" in s})


def _print_inventory(inv: Inventory, plan: Plan) -> None:
    for n in inv.notices:
        print(f"! {n}")
    for section in inv.sections:
        print(f"\n{section.title}  [{section.id}]")
        for item in section.items:
            if item.default == Default.INFO:
                mark = "i"
            else:
                mark = "x" if plan.has(section.id, item.id) else " "
            size = f"  {fmt.size(item.size)}" if item.size else ""
            print(f"  [{mark}] {item.label}{size}   ({section.id}/{item.id})")
            if item.alternative and item.default != Default.INFO:
                print("        " + _("or instead: {item}").format(item="/".join(item.alternative)))


# ---------------------------------------------------------------- commands


def cmd_backup(args: argparse.Namespace) -> int:
    from distrohopper.core.keyring import PasswordStore
    from distrohopper.engine import runs
    from distrohopper.storage.target import Target

    paths = AppPaths.from_env().ensure()
    job: Job | None = None
    if args.job:
        job = JobStore(paths).get(args.job)
        if job is None:
            print(_("No job with id {id}").format(id=args.job), file=sys.stderr)
            return 2
    if job is None and not args.to:
        print(_("Say where the copy goes with --to, or run a saved job with --job."), file=sys.stderr)
        return 2
    ctx = _context(args, unattended=args.unattended)
    try:
        inv = runs.export_inventory(ctx, sizes=not args.unattended)
        previous = job.plan if job else None
        plan = Plan.from_inventory(inv, previous)
        _apply_selection(plan, inv, args.select or [], args.exclude or [])
        password = ""
        if job:
            password = PasswordStore(paths, ctx.runner).get(job.id) or ""
        if not password and not args.unattended:
            password = _password(
                args, _("Password of the copy (keys and passwords are encrypted with it)"), confirm=True
            )
        if job:
            req = runs.request_from_job(job, password, plan)
            if not args.unattended:
                req.secrets = "encrypt" if password else ("skip" if args.no_secrets else "plain")
        else:
            req = runs.ExportRequest(
                target=Target.parse(args.to),
                plan=plan,
                backend=args.backend,
                password=password,
                secrets="skip" if args.no_secrets else ("encrypt" if password else "plain"),
                snapshot=args.snapshot,
            )
        if args.dry_run_plan:
            _print_inventory(inv, plan)
            return 0
        req.inventory = inv
        out = runs.run_export(ctx, req)
        _summary(out)
        if args.unattended and ctx.settings.notifications:
            _notify(out)
        return 0 if out.status in ("ok", "warning", "postponed") else 1
    finally:
        ctx.close()


def _found_copy(args: argparse.Namespace, ctx: Any):
    from distrohopper.storage import default_places, discover, discover_remote, scan_folder
    from distrohopper.storage.target import Target

    if args.source:
        target = Target.parse(args.source)
        copies = discover_remote(target, ctx.runner) if target.remote else scan_folder(Path(target.path))
    else:
        copies = discover(default_places(ctx.system.user, ctx.home, ctx.paths.received))
    if args.copy:
        copies = [c for c in copies if c.copy_dir == args.copy or c.host == args.copy]
    if not copies:
        raise SystemExit(_("No copy found. Connect the disk or give its folder with --from."))
    if len(copies) > 1 and not args.copy:
        print(_("More copies found, the most recent is used (choose with --copy):"))
        for c in copies:
            print(f"  {c.copy_dir}  {c.host}  {c.distro}  {fmt.date_time(c.updated)}  {c.location}")
    return copies[0]


def cmd_restore(args: argparse.Namespace) -> int:
    from distrohopper.engine import runs

    preview = args.preview or args.command == "preview"
    ctx = _context(args, dry_run=preview)
    try:
        found = _found_copy(args, ctx)
        if found.backend == "legacy":
            print(
                _(
                    "This copy was made by version 2 of the program (the single script): restore it with "
                    "legacy/migrazione-linux-v2.sh."
                ),
                file=sys.stderr,
            )
            return 2
        password = ""
        if found.encrypted:
            password = _password(args, _("Password of the copy"))
        try:
            copy = runs.open_copy(ctx, found, password, version_id=args.snapshot_id or "")
        except runs.PasswordNeeded as exc:
            print(str(exc), file=sys.stderr)
            return 3
        inv = runs.restore_inventory(ctx, copy)
        plan = Plan.from_inventory(inv)
        _apply_selection(plan, inv, args.select or [], args.exclude or [])
        if not args.yes and not preview:
            _print_inventory(inv, plan)
            if input("\n" + _("Restore the selected items? [y/N] ")).strip().lower() not in (
                "y",
                "s",
                "yes",
                "si",
                "sì",
            ):
                return 1
        out = runs.run_restore(ctx, copy, plan)
        _summary(out)
        return 0 if out.status in ("ok", "warning") else 1
    finally:
        ctx.close()


def cmd_inventory(args: argparse.Namespace) -> int:
    from distrohopper.engine import runs

    ctx = _context(args, dry_run=True)
    try:
        if args.source or args.copy:
            found = _found_copy(args, ctx)
            password = _password(args, _("Password of the copy")) if found.encrypted else ""
            inv = runs.restore_inventory(ctx, runs.open_copy(ctx, found, password))
        else:
            inv = runs.export_inventory(ctx, sizes=not args.fast)
        if args.json:
            print(json.dumps(inv.to_dict(), indent=2, ensure_ascii=False))
        else:
            _print_inventory(inv, Plan.from_inventory(inv))
        return 0
    finally:
        ctx.close()


def cmd_copies(args: argparse.Namespace) -> int:
    from distrohopper.core.runner import Runner
    from distrohopper.storage import default_places, discover, scan_folder
    from distrohopper.system.info import detect

    paths = AppPaths.from_env()
    if args.places:
        copies = [c for p in args.places for c in scan_folder(Path(p))]
    else:
        info = detect(Runner())
        copies = discover(default_places(info.user, Path(info.home), paths.received))
    if args.json:
        print(
            json.dumps(
                [{**c.__dict__, "target": str(c.target), "location": c.location} for c in copies],
                indent=2,
                ensure_ascii=False,
            )
        )
        return 0
    if not copies:
        print(_("No copy found."))
    for c in copies:
        lock = _("encrypted") if c.encrypted else ""
        print(f"{c.host:<16} {c.distro:<28} {fmt.date_time(c.updated):<17} {c.backend:<7} {lock:<10} {c.location}")
    return 0


def cmd_jobs(args: argparse.Namespace) -> int:
    from distrohopper.core.runner import Runner
    from distrohopper.engine import schedule

    paths = AppPaths.from_env().ensure()
    store = JobStore(paths)
    runner = Runner()
    if args.action == "list":
        for job in store.all():
            state = _("on") if schedule.is_enabled(runner, job) else _("off")
            print(f"{job.id:<28} {job.name:<24} {job.schedule:<8} {state:<4} {fmt.when(job.last_run):<18} {job.target}")
        return 0
    job = store.get(args.id or "")
    if job is None:
        print(_("No job with id {id}").format(id=args.id), file=sys.stderr)
        return 2
    if args.action == "show":
        print(json.dumps(job.to_dict(), indent=2, ensure_ascii=False))
    elif args.action == "delete":
        schedule.disable(paths, runner, job)
        store.delete(job.id)
    elif args.action in ("enable", "disable"):
        if args.action == "enable":
            job.schedule = args.every or (job.schedule if job.schedule != "off" else "weekly")
            store.save(job)
            if not schedule.enable(paths, runner, job):
                print(_("The systemd timer could not be turned on."), file=sys.stderr)
                return 1
        else:
            job.schedule = "off"
            store.save(job)
            schedule.disable(paths, runner, job)
    elif args.action == "run":
        return 0 if schedule.run_now(runner, job) else 1
    return 0


def cmd_history(args: argparse.Namespace) -> int:
    from distrohopper.core.history import History

    records = History(AppPaths.from_env().ensure()).all(limit=args.limit)
    if args.json:
        print(json.dumps([r.__dict__ for r in records], indent=2, ensure_ascii=False))
        return 0
    for r in records:
        print(
            f"{r.id:<22} {r.kind:<8} {r.status:<9} {fmt.date_time(r.started):<17} {fmt.duration(r.seconds):<12} {r.title}"
        )
    return 0


def cmd_undo(args: argparse.Namespace) -> int:
    from distrohopper.core.history import History
    from distrohopper.engine import runs

    paths = AppPaths.from_env().ensure()
    rec = next((r for r in History(paths).all() if r.id == args.run), None)
    if rec is None or rec.kind != "restore":
        print(_("No restore with id {id}").format(id=args.run), file=sys.stderr)
        return 2
    ctx = _context(args)
    try:
        out = runs.undo_restore(ctx, rec)
        _summary(out)
        return 0
    finally:
        ctx.close()


def cmd_verify(args: argparse.Namespace) -> int:
    from distrohopper.engine import runs

    ctx = _context(args)
    try:
        found = _found_copy(args, ctx)
        password = _password(args, _("Password of the copy")) if found.backend == "restic" else ""
        out = runs.verify_copy(ctx, runs.open_copy(ctx, found, password), args.read_percent)
        _summary(out)
        return 0 if out.status != "error" else 1
    finally:
        ctx.close()


def cmd_menu(args: argparse.Namespace) -> int:
    from distrohopper.engine import desktop_entry

    if args.action == "install":
        path = desktop_entry.install()
        print(_("DistroHOPper is in the applications menu ({path}).").format(path=path))
    else:
        desktop_entry.uninstall()
        print(_("DistroHOPper was removed from the applications menu."))
    return 0


def cmd_restic(args: argparse.Namespace) -> int:
    from distrohopper.storage import restic_bin

    paths = AppPaths.from_env().ensure()
    try:
        dest = restic_bin.download(paths, lambda done, total: None)
    except OSError as exc:
        print(_("Download failed: {error}").format(error=exc), file=sys.stderr)
        return 1
    print(_("restic installed in {path}").format(path=dest))
    return 0


def cmd_receive(args: argparse.Namespace) -> int:
    from distrohopper.transfer.cli import receive

    return receive(args)


def cmd_send(args: argparse.Namespace) -> int:
    from distrohopper.transfer.cli import send

    return send(args)


def _summary(out: Any) -> None:
    rep = out.report
    print()
    titles = {
        "ok": _("Done."),
        "warning": _("Done, with something to check."),
        "error": _("Not completed."),
        "cancelled": _("Stopped."),
        "postponed": _("Postponed."),
    }
    print(titles.get(out.status, out.status))
    if out.message:
        print(out.message)
    if rep.manual:
        print("\n" + _("To do by hand:"))
        for n in rep.manual:
            print(f"  → {n.text}")
    if rep.warnings:
        print("\n" + _("To check:"))
        for n in rep.warnings:
            print(f"  ! {n.text}")
    if out.record:
        print("\n" + _("Full log: {path}").format(path=out.record.log))
    if rep.reboot_recommended:
        print(_("Restart the computer to apply everything."))


def _notify(out: Any) -> None:
    import shutil
    import subprocess

    if not shutil.which("notify-send"):
        return
    title = {"ok": _("Copy updated"), "warning": _("Copy updated with warnings"), "postponed": _("Copy postponed")}.get(
        out.status, _("Copy not completed")
    )
    subprocess.run(
        ["notify-send", "-a", APP_NAME, "-i", "drive-harddisk", title, out.message or (out.details.get("copy") or "")],
        capture_output=True,
    )


# ---------------------------------------------------------------- parser


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="distrohopper", description=_("Back up this Linux system and bring it back on any distribution.")
    )
    p.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help=_("print events as JSON lines"))
    common.add_argument("-v", "--verbose", action="store_true", help=_("show every command and its output"))
    common.add_argument("--password-file", help=_("read the password from this file"))
    common.add_argument("--password-env", help=_("read the password from this environment variable"))
    sub = p.add_subparsers(dest="command")

    sub.add_parser("gui", help=_("open the graphical interface"))

    b = sub.add_parser("backup", parents=[common], help=_("save or update the copy of this system"))
    b.add_argument("--to", help=_("destination: a folder, or ssh://user@host/path"))
    b.add_argument("--job", help=_("run a saved job"))
    b.add_argument("--backend", choices=("auto", "mirror", "restic"), default="auto")
    b.add_argument("--select", nargs="*", metavar="SECTION[/ITEM]")
    b.add_argument("--exclude", nargs="*", metavar="SECTION[/ITEM]")
    b.add_argument("--no-secrets", action="store_true", help=_("leave keys, passwords and system data out"))
    b.add_argument("--snapshot", choices=("auto", "always", "never"), default="auto")
    b.add_argument(
        "--unattended", action="store_true", help=_("scheduled copy: no questions, postpone if the disk is missing")
    )
    b.add_argument("--plan", dest="dry_run_plan", action="store_true", help=_("show what would be copied and stop"))
    b.set_defaults(func=cmd_backup)

    for name, helptext in (
        ("restore", _("restore a copy on this system")),
        ("preview", _("show what a restore would do")),
    ):
        r = sub.add_parser(name, parents=[common], help=helptext)
        r.add_argument("--from", dest="source", help=_("folder or ssh://user@host/path with the copy"))
        r.add_argument("--copy", help=_("which copy, by computer name or folder name"))
        r.add_argument("--snapshot-id", help=_("restore this restic metadata snapshot instead of the latest"))
        r.add_argument("--select", nargs="*", metavar="SECTION[/ITEM]")
        r.add_argument("--exclude", nargs="*", metavar="SECTION[/ITEM]")
        r.add_argument("--preview", action="store_true")
        r.add_argument("-y", "--yes", action="store_true", help=_("do not ask for confirmation"))
        r.set_defaults(func=cmd_restore)

    i = sub.add_parser("inventory", parents=[common], help=_("list what can be saved (or restored from a copy)"))
    i.add_argument("--from", dest="source")
    i.add_argument("--copy")
    i.add_argument("--fast", action="store_true", help=_("skip measuring sizes"))
    i.set_defaults(func=cmd_inventory)

    c = sub.add_parser("copies", help=_("list the copies on connected disks"))
    c.add_argument("places", nargs="*")
    c.add_argument("--json", action="store_true")
    c.set_defaults(func=cmd_copies)

    j = sub.add_parser("jobs", help=_("saved jobs and their schedule"))
    j.add_argument("action", choices=("list", "show", "run", "enable", "disable", "delete"))
    j.add_argument("id", nargs="?")
    j.add_argument("--every", choices=("daily", "weekly", "monthly"))
    j.set_defaults(func=cmd_jobs)

    h = sub.add_parser("history", help=_("past operations"))
    h.add_argument("--limit", type=int, default=50)
    h.add_argument("--json", action="store_true")
    h.set_defaults(func=cmd_history)

    u = sub.add_parser("undo", parents=[common], help=_("put back the home files a restore replaced"))
    u.add_argument("run", help=_("id of the restore, from 'history'"))
    u.set_defaults(func=cmd_undo)

    v = sub.add_parser("verify", parents=[common], help=_("check that a copy can be read back"))
    v.add_argument("--from", dest="source")
    v.add_argument("--copy")
    v.add_argument("--read-percent", type=int, default=5)
    v.set_defaults(func=cmd_verify)

    rs = sub.add_parser("get-restic", help=_("download the official restic build"))
    rs.set_defaults(func=cmd_restic)

    mn = sub.add_parser("menu", help=_("add this program to the applications menu, or remove it"))
    mn.add_argument("action", choices=("install", "remove"))
    mn.set_defaults(func=cmd_menu)

    rc = sub.add_parser("receive", parents=[common], help=_("receive a copy from another computer on the network"))
    rc.add_argument("--into", help=_("folder where the received copy is kept"))
    rc.add_argument("--port", type=int, default=0)
    rc.set_defaults(func=cmd_receive)

    sd = sub.add_parser("send", parents=[common], help=_("send this system to another computer on the network"))
    sd.add_argument(
        "--to", dest="peer", help=_("address of the receiving computer (host:port); found automatically if omitted")
    )
    sd.add_argument("--code", help=_("the code shown by the receiving computer"))
    sd.add_argument("--select", nargs="*", metavar="SECTION[/ITEM]")
    sd.add_argument("--exclude", nargs="*", metavar="SECTION[/ITEM]")
    sd.add_argument("--no-secrets", action="store_true")
    sd.set_defaults(func=cmd_send)
    return p


def main(argv: list[str] | None = None) -> int:
    from distrohopper.core import frozen

    # First of all: programs started by the portable executable must use the system's libraries.
    frozen.restore_environment()
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--check-tools"]:
        return frozen.check_tools()
    if argv[:1] == ["--askpass"]:
        from distrohopper.gui.app import askpass

        return askpass(" ".join(argv[1:]))
    if argv[:1] == ["--privileged-helper"]:
        from distrohopper.privileged.helper import main as helper_main

        return helper_main()
    paths = AppPaths.from_env()
    i18n.setup(Settings.load(paths).language or None)
    if os.geteuid() == 0:
        print(
            _("Run {app} as your normal user, not as root: it asks for the administrator password when needed.").format(
                app=APP_NAME
            ),
            file=sys.stderr,
        )
        return 1
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command in (None, "gui"):
        if args.command == "gui" or os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
            try:
                from distrohopper.gui.app import main as gui_main
            except ImportError as exc:
                if (
                    getattr(exc, "name", "")
                    and str(exc.name).startswith("PySide6")
                    and "cannot open shared object" not in str(exc)
                ):
                    print(_("The graphical interface needs PySide6: pip install PySide6-Essentials"), file=sys.stderr)
                else:
                    print(_("The graphical interface could not start: {error}").format(error=exc), file=sys.stderr)
                return 1
            return gui_main()
        parser.print_help()
        return 0
    try:
        from distrohopper.engine.runs import RunError
        from distrohopper.storage.restic import ResticError

        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, RunError, ResticError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
