"""Sending and receiving as engine operations, used by both the GUI and the CLI."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

from distrohopper.core.history import History
from distrohopper.core.i18n import _
from distrohopper.core.model import Inventory, Plan
from distrohopper.engine.context import RunContext
from distrohopper.engine.runs import ExportRequest, Outcome, run_export
from distrohopper.storage import FoundCopy
from distrohopper.storage.base import copy_name
from distrohopper.storage.target import Target
from distrohopper.transfer import protocol
from distrohopper.transfer.client import Connection, NetworkWriter
from distrohopper.transfer.server import Receiver


def connect(host: str, port: int, code: str) -> Connection:
    """Raises protocol.AuthFailed for a wrong code, OSError when the computer cannot be reached."""
    return Connection(host, port, code)


def send(
    ctx: RunContext, connection: Connection, plan: Plan, inventory: Inventory | None, secrets: bool = True
) -> Outcome:
    from distrohopper.modules.secure import machine_fingerprint

    source = {**ctx.system.to_dict(), "machine": machine_fingerprint()}
    writer = NetworkWriter(connection, copy_name(ctx.system.host), source, ctx.own_excludes())
    req = ExportRequest(
        target=Target("/" + connection.peer_host),
        plan=plan,
        inventory=inventory,
        secrets="encrypt" if secrets else "skip",
        snapshot="auto",
        writer=writer,
    )
    done = threading.Event()

    def watch() -> None:
        while not done.wait(0.1):
            if ctx.events.cancel_event.is_set():
                connection.close()
                return

    threading.Thread(target=watch, daemon=True).start()
    try:
        out = run_export(ctx, req)
    finally:
        done.set()
        connection.close()
    return out


def receive(
    ctx: RunContext,
    into: Path | None = None,
    port: int = protocol.PORT,
    on_ready: Callable[[Receiver], None] | None = None,
) -> tuple[Outcome, FoundCopy | None]:
    """Wait for a sender. ``on_ready`` gets the receiver as soon as its code can be shown."""
    from distrohopper.engine.runs import Outcome as _Outcome

    into = into or ctx.paths.received
    into.mkdir(parents=True, exist_ok=True)
    history = History(ctx.paths)
    record = history.start("receive", _("Copy received over the network"), str(into))
    receiver = Receiver(ctx.events, into, ctx.system.host, ctx.system.distro_name, port)
    stop = ctx.events.cancel_event
    done = threading.Event()

    def watch() -> None:
        while not done.wait(0.1):
            if stop.is_set():
                receiver.stop()
                return

    threading.Thread(target=watch, daemon=True).start()
    try:
        if on_ready:
            on_ready(receiver)
        session = receiver.serve()
    finally:
        done.set()
        receiver.stop()
    found = None
    if session.finished and session.copy_path is not None:
        from distrohopper.storage import scan_folder

        found = next(iter(scan_folder(session.copy_path)), None)
        ctx.events.ok(_("Copy of {host} received: {size}").format(host=session.host, size=_size(session.bytes)))
        status = ctx.events.report.status
    else:
        status = "cancelled" if stop.is_set() else "error"
    history.finish(record, status, ctx.events.report, copy=str(session.copy_path or ""), bytes=session.bytes)
    return _Outcome(status, ctx.events.report, record), found


def _size(n: int) -> str:
    from distrohopper.core import fmt

    return fmt.size(n)
