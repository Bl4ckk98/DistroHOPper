"""The receiving computer: shows a code, waits for the sender, writes the copy."""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import socket
import tarfile
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from distrohopper.core.events import Emitter
from distrohopper.core.files import write_atomic, write_json
from distrohopper.core.i18n import _
from distrohopper.system.disks import free_space
from distrohopper.transfer import protocol as p

_CATEGORY = re.compile(r"^[a-z]{1,32}$")
_RELPATH = re.compile(r"^(secure|containers)(/[A-Za-z0-9._@+-]+){1,3}$")
_COPY_DIR = re.compile(r"^distrohopper-[A-Za-z0-9._-]{1,80}$")
MAX_ATTEMPTS = 5


@dataclass
class Session:
    peer: str = ""
    host: str = ""
    distro: str = ""
    copy_path: Path | None = None
    finished: bool = False
    bytes: int = 0
    started: float = field(default_factory=time.time)


class Receiver:
    def __init__(self, events: Emitter, into: Path, host: str, distro: str, port: int = p.PORT):
        self.events = events
        self.into = into
        self.host = host
        self.distro = distro
        self.code = p.new_code()
        self.port = port
        self.session = Session()
        self._stop = threading.Event()
        self._active = None
        self._tmp = tempfile.mkdtemp(prefix="distrohopper-receive-")
        cert, key = p.make_certificate(self._tmp)
        self.context = p.server_context(cert, key)
        with open(cert, "rb") as fh:
            import ssl

            der = ssl.PEM_cert_to_DER_cert(fh.read().decode())
        self.fingerprint = p.fingerprint(der)
        self.key = p.derive_key(self.code, self.fingerprint)
        self.sock = self._listen(port)
        self.port = self.sock.getsockname()[1]
        self.attempts = 0

    def _listen(self, port: int) -> socket.socket:
        for candidate in (port, 0):
            try:
                s = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
                s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
                address: tuple = ("::", candidate)
            except OSError:  # IPv6 turned off on this computer
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                address = ("0.0.0.0", candidate)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(address)
            except OSError:
                s.close()
                continue
            s.listen(2)
            s.settimeout(0.5)
            return s
        raise OSError("cannot open a network port")

    def addresses(self) -> list[str]:
        """This computer's addresses on the local network, for the sender who types them by hand."""
        out = []
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                ip = info[4][0]
                if not ip.startswith("127.") and ip not in out:
                    out.append(ip)
        except OSError:
            pass
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("192.0.2.1", 9))  # no packet is sent: this only picks the outgoing interface
            ip = s.getsockname()[0]
            s.close()
            if ip not in out:
                out.insert(0, ip)
        except OSError:
            pass
        return out

    # ------------------------------------------------------------ discovery

    def _announce(self) -> None:
        payload = p.announce_payload(self.host, self.distro, self.port, self.fingerprint)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        while not self._stop.wait(1.0):
            if self.session.peer:
                continue
            for addr in ("255.255.255.255", "<broadcast>"):
                try:
                    s.sendto(payload, (addr, p.DISCOVERY_PORT))
                    break
                except OSError:
                    continue
        s.close()

    # ------------------------------------------------------------ serving

    def serve(self) -> Session:
        """Wait for one sender and receive its copy. Returns when the copy is complete or stopped."""
        threading.Thread(target=self._announce, daemon=True).start()
        try:
            while not self._stop.is_set():
                try:
                    raw, addr = self.sock.accept()
                except TimeoutError:
                    continue
                except OSError:
                    break
                raw.settimeout(60)
                self._active = raw
                try:
                    conn = self.context.wrap_socket(raw, server_side=True)
                    self._active = conn
                except OSError:
                    raw.close()
                    continue
                try:
                    if self._handle(conn, addr[0]):
                        break
                except (p.ProtocolError, OSError, ValueError, tarfile.TarError) as exc:
                    self.events.warning(_("The transfer stopped: {error}").format(error=exc))
                    if self.session.peer:
                        break
                finally:
                    conn.close()
                    self._active = None
                if self.attempts >= MAX_ATTEMPTS:
                    self.events.error(_("Too many wrong codes: reception stopped. Start it again for a new code."))
                    break
        finally:
            self.stop()
        return self.session

    def stop(self) -> None:
        self._stop.set()
        if self._active is not None:
            try:
                self._active.shutdown(socket.SHUT_RDWR)
                self._active.close()
            except OSError:
                pass
        try:
            self.sock.close()
        except OSError:
            pass
        shutil.rmtree(self._tmp, ignore_errors=True)

    def _handle(self, conn: Any, peer: str) -> bool:
        ch = p.Channel(conn)
        nonce_s = secrets.token_hex(16)
        ch.send_json({"hello": p.MAGIC, "v": p.VERSION, "host": self.host, "distro": self.distro, "nonce": nonce_s})
        auth = ch.recv_json()
        nonce_c = str(auth.get("nonce", ""))
        if not secrets.compare_digest(str(auth.get("proof", "")), p.proof(self.key, "client", nonce_s, nonce_c)):
            self.attempts += 1
            ch.send_json({"error": "wrong code"})
            return False
        ch.send_json({"ok": True, "proof": p.proof(self.key, "server", nonce_c, nonce_s)})
        conn.settimeout(600)
        self.session.peer = peer
        self.events.ok(_("Connected to {peer}").format(peer=peer))
        while True:
            msg = ch.recv_json()
            op = msg.get("op")
            if op == "done":
                self.session.finished = True
                ch.send_json({"ok": True})
                return True
            try:
                reply = self._op(ch, op, msg)
            except (OSError, ValueError, tarfile.TarError) as exc:
                reply = {"error": str(exc)}
            ch.send_json(reply or {"ok": True})
            self.session.bytes = ch.received

    def _root(self) -> Path:
        if self.session.copy_path is None:
            raise ValueError("the copy is not open")
        return self.session.copy_path

    def _op(self, ch: p.Channel, op: str, msg: dict[str, Any]) -> dict[str, Any] | None:
        ev = self.events
        if op == "open":
            name = str(msg.get("copy_dir", ""))
            if not _COPY_DIR.match(name):
                raise ValueError("bad copy name")
            source = msg.get("source") or {}
            self.session.host, self.session.distro = str(source.get("host", "?")), str(source.get("distro_name", ""))
            root = self.into / name
            if root.exists():
                shutil.rmtree(root)
            root.mkdir(parents=True)
            os.chmod(root, 0o700)
            self.session.copy_path = root
            ev.info(
                _("Receiving the copy of {host} ({distro})").format(host=self.session.host, distro=self.session.distro)
            )
            return {"ok": True, "free": free_space(self.into)[0]}
        if op in ("tree", "dir"):
            name = str(msg.get("category" if op == "tree" else "name", ""))
            if not _CATEGORY.match(name):
                raise ValueError("bad name")
            dest = self._root() / ("data" if op == "tree" else "") / name
            shutil.rmtree(dest, ignore_errors=True)
            dest.mkdir(parents=True)
            title = str(msg.get("title") or name)
            total = int(msg.get("size") or 0)
            with ev.step(f"receive-{name}", title):
                reader = p.ChannelReader(ch, lambda n: ev.progress(min(n / total, 1.0) if total else None, n, total))
                with tarfile.open(fileobj=reader, mode="r|") as tar:  # type: ignore[arg-type]
                    tar.extractall(dest, filter="tar")
                reader.drain()
                ev.ok(title)
            return {"ok": True}
        if op in ("file", "stream"):
            rel = str(msg.get("path", ""))
            if not _RELPATH.match(rel) or ".." in rel:
                raise ValueError("bad path")
            dest = self._root() / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.chmod(dest.parent, 0o700)
            partial = dest.with_name(dest.name + ".partial")
            reader = p.ChannelReader(ch, lambda n: ev.progress(None, n))
            with open(partial, "wb") as fh:
                while chunk := reader.read(1 << 20):
                    fh.write(chunk)
            os.chmod(partial, 0o600)
            os.replace(partial, dest)
            return {"ok": True}
        if op == "drop_tree":
            name = str(msg.get("category", ""))
            if _CATEGORY.match(name):
                shutil.rmtree(self._root() / "data" / name, ignore_errors=True)
            return {"ok": True}
        if op == "drop_file":
            rel = str(msg.get("path", ""))
            if _RELPATH.match(rel) and ".." not in rel:
                (self._root() / rel).unlink(missing_ok=True)
            return {"ok": True}
        if op == "commit":
            manifest = msg.get("manifest") or {}
            manifest["received"] = {"from": self.session.peer, "at": time.time()}
            write_json(self._root() / "manifest.json", manifest)
            write_atomic(
                self._root() / "README.txt",
                _("Copy received from {host} over the network.\n").format(host=self.session.host),
            )
            return {"ok": True}
        raise ValueError(f"unknown request {op!r}")


def received_manifest(path: Path) -> dict[str, Any]:
    try:
        return json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
