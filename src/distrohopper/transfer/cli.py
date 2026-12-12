"""``distrohopper receive`` and ``distrohopper send``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from distrohopper.core.i18n import _
from distrohopper.core.model import Plan
from distrohopper.transfer import protocol


def receive(args: argparse.Namespace) -> int:
    from distrohopper.cli.main import _context, _summary
    from distrohopper.transfer import session

    ctx = _context(args)
    try:

        def ready(receiver) -> None:
            print(_("This computer is ready to receive."))
            print(_("On the other computer choose Send, or run: distrohopper send"))
            print()
            print("    " + _("Code: {code}").format(code=receiver.code))
            print(
                "    "
                + _("Address: {addr}").format(
                    addr=", ".join(f"{a}:{receiver.port}" for a in receiver.addresses()) or "?"
                )
            )
            print()

        out, found = session.receive(ctx, Path(args.into) if args.into else None, args.port or protocol.PORT, ready)
        _summary(out)
        if found:
            print(_("To restore it now: distrohopper restore --from {path}").format(path=found.target.path))
        return 0 if found else 1
    finally:
        ctx.close()


def send(args: argparse.Namespace) -> int:
    from distrohopper.cli.main import _apply_selection, _context, _summary
    from distrohopper.engine import runs
    from distrohopper.transfer import client, session

    ctx = _context(args)
    try:
        if args.peer:
            host, _sep, port = args.peer.rpartition(":")
            if not host:
                host, port = args.peer, str(protocol.PORT)
            peer = (host.strip("[]"), int(port))
        else:
            print(_("Looking for the receiving computer on the network..."))
            found = client.discover(4)
            if not found:
                print(
                    _("No computer is waiting. Start Receive on the other computer, or give its address with --to."),
                    file=sys.stderr,
                )
                return 2
            chosen = found[0]
            print(
                _("Found {host} ({distro}) at {addr}").format(
                    host=chosen["host"], distro=chosen.get("distro", ""), addr=chosen["address"]
                )
            )
            peer = (chosen["address"], chosen["port"])
        code = args.code or input(_("Code shown on the other computer: "))
        try:
            conn = session.connect(peer[0], peer[1], code)
        except protocol.AuthFailed:
            print(_("The code is wrong."), file=sys.stderr)
            return 3
        except OSError as exc:
            print(
                _("Cannot reach {host}: {error}. A firewall on the other computer may block port {port}.").format(
                    host=peer[0], error=exc, port=peer[1]
                ),
                file=sys.stderr,
            )
            return 2
        inv = runs.export_inventory(ctx)
        plan = Plan.from_inventory(inv)
        _apply_selection(plan, inv, args.select or [], args.exclude or [])
        out = session.send(ctx, conn, plan, inv, secrets=not args.no_secrets)
        _summary(out)
        return 0 if out.status in ("ok", "warning") else 1
    finally:
        ctx.close()
