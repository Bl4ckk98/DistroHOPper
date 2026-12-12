"""Direct transfer on this computer: a receiver and a sender talking over 127.0.0.1."""

from __future__ import annotations

import threading
import time

import pytest

from conftest import needs
from distrohopper.core.model import Plan
from distrohopper.engine import runs
from distrohopper.transfer import protocol, session
from distrohopper.transfer.server import Receiver


def test_code_and_proofs():
    code = protocol.new_code()
    assert len(code) == 14 and code.count("-") == 2
    assert protocol.normalize_code(code.lower().replace("-", " ")) == code.replace("-", "")
    assert protocol.normalize_code("o0-il1") == "00111"  # O and 0, I and L and 1 are the same
    key = protocol.derive_key(code, "fp-of-the-receiver")
    other = protocol.derive_key(code, "fp-of-a-machine-in-the-middle")
    assert key != other
    assert protocol.proof(key, "client", "a", "b") != protocol.proof(other, "client", "a", "b")
    assert protocol.proof(key, "client", "a", "b") != protocol.proof(key, "server", "a", "b")


def _home(root, files):
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return root


@needs("openssl", "tar")
def test_send_receive_restore(tmp_path, make_context):
    sender_home = _home(
        tmp_path / "a" / "anna",
        {
            ".config/editor/settings.ini": "theme=dark\n",
            ".ssh/id_ed25519": "KEY",
            "Pictures/holiday.jpg": "JPEG",
            "Pictures/Cache/thumb": "x",
        },
    )
    receiver_home = _home(tmp_path / "b" / "anna", {".config/keep.conf": "keep"})
    rctx = make_context(receiver_home, host="new-pc")
    holder: dict = {}
    ready = threading.Event()

    def on_ready(receiver: Receiver) -> None:
        holder["receiver"] = receiver
        ready.set()

    result: dict = {}
    t = threading.Thread(
        target=lambda: result.update(zip(("out", "found"), session.receive(rctx, port=0, on_ready=on_ready)))
    )
    t.start()
    assert ready.wait(10)
    receiver: Receiver = holder["receiver"]

    with pytest.raises(protocol.AuthFailed):
        session.connect("127.0.0.1", receiver.port, "AAAA-BBBB-CCCC")
    assert receiver.attempts == 1

    sctx = make_context(sender_home, host="old-pc")
    inv = runs.export_inventory(sctx)
    plan = Plan.from_inventory(inv)
    conn = session.connect("127.0.0.1", receiver.port, receiver.code.lower())
    out = session.send(sctx, conn, plan, inv)
    assert out.status in ("ok", "warning"), [n.text for n in out.report.errors]
    t.join(30)
    assert not t.is_alive()
    found = result["found"]
    assert found is not None and found.host == "old-pc"
    copy_root = found.target.join(found.copy_dir).path
    assert (tmp_path / "b").exists()
    from pathlib import Path

    root = Path(copy_root)
    assert (root / "data/config/.config/editor/settings.ini").read_text() == "theme=dark\n"
    assert (root / "data/secrets/.ssh/id_ed25519").read_text() == "KEY"
    assert oct(root.stat().st_mode & 0o777) == "0o700"

    time.sleep(0.1)
    ctx = make_context(receiver_home, host="new-pc")
    copy = runs.open_copy(ctx, found)
    rinv = runs.restore_inventory(ctx, copy)
    rout = runs.run_restore(ctx, copy, Plan.from_inventory(rinv))
    assert rout.status in ("ok", "warning"), [n.text for n in rout.report.errors]
    assert (receiver_home / ".config/editor/settings.ini").read_text() == "theme=dark\n"
    assert (receiver_home / ".config/keep.conf").read_text() == "keep"
    assert (receiver_home / ".ssh/id_ed25519").read_text() == "KEY"
    assert (receiver_home / "Pictures/holiday.jpg").read_text() == "JPEG"
