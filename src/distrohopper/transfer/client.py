"""The sending computer: finds the receiver, proves the code, streams the copy.

:class:`NetworkWriter` is a storage backend like the others, so a transfer
is an ordinary export whose destination is the other computer.
"""

from __future__ import annotations

import os
import secrets
import socket
import subprocess
import tarfile
import time
from pathlib import Path
from typing import Any

from distrohopper.core.patterns import Matcher
from distrohopper.core.runner import Runner
from distrohopper.storage.base import CopyWriter, TreeResult
from distrohopper.storage.restic import _scan_size
from distrohopper.storage.target import Target
from distrohopper.transfer import protocol as p


def discover(seconds: float = 3.0) -> list[dict[str, Any]]:
    """Receivers announcing themselves on the local network."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
    except (AttributeError, OSError):
        pass
    found: dict[tuple[str, int], dict[str, Any]] = {}
    try:
        s.bind(("", p.DISCOVERY_PORT))
    except OSError:
        s.close()
        return []
    s.settimeout(0.3)
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            data, addr = s.recvfrom(2048)
        except TimeoutError:
            continue
        except OSError:
            break
        msg = p.parse_announce(data)
        if msg:
            msg["address"] = addr[0]
            found[(addr[0], msg["port"])] = msg
    s.close()
    return list(found.values())


class Connection:
    def __init__(self, host: str, port: int, code: str, timeout: float = 15):
        raw = socket.create_connection((host, port), timeout=timeout)
        self.conn = p.client_context().wrap_socket(raw)
        der = self.conn.getpeercert(binary_form=True) or b""
        self.fingerprint = p.fingerprint(der)
        self.ch = p.Channel(self.conn)
        hello = self.ch.recv_json()
        if hello.get("hello") != p.MAGIC or hello.get("v") != p.VERSION:
            raise p.ProtocolError("the other computer runs an incompatible version")
        self.peer_host = str(hello.get("host", host))
        self.peer_distro = str(hello.get("distro", ""))
        key = p.derive_key(code, self.fingerprint)
        nonce_c = secrets.token_hex(16)
        self.ch.send_json({"nonce": nonce_c, "proof": p.proof(key, "client", str(hello.get("nonce")), nonce_c)})
        try:
            reply = self.ch.recv_json()
        except p.ProtocolError as exc:
            raise p.AuthFailed(str(exc)) from exc
        if not secrets.compare_digest(
            str(reply.get("proof", "")), p.proof(key, "server", nonce_c, str(hello.get("nonce")))
        ):
            raise p.AuthFailed("the other computer did not prove the code")
        self.conn.settimeout(600)

    def request(self, msg: dict[str, Any]) -> dict[str, Any]:
        self.ch.send_json(msg)
        return self.ch.recv_json()

    def close(self) -> None:
        try:
            self.ch.send_json({"op": "done"})
            self.ch.recv_json()
        except (OSError, p.ProtocolError):
            pass
        self.conn.close()


class NetworkWriter(CopyWriter):
    """Sends the copy to a receiving computer instead of a disk."""

    backend = "network"

    def __init__(
        self, connection: Connection, copy_dir: str, source: dict[str, Any], extra_excludes: list[str] | None = None
    ):
        self.connection = connection
        self.copy_dir = copy_dir
        self.source = source
        self.target = Target(f"/{connection.peer_host}")
        self.root = self.target
        self.extra_excludes = list(extra_excludes or [])
        self._free: int | None = None

    @property
    def encrypts_everything(self) -> bool:
        return True  # the channel is encrypted, and the copy lands in the receiver's private folder

    def open(self) -> dict[str, Any] | None:
        reply = self.connection.request({"op": "open", "copy_dir": self.copy_dir, "source": self.source})
        self._free = reply.get("free")
        return None

    def free_space(self) -> int | None:
        return self._free

    def estimate(self, category: str, source_root: Path, roots: list[str], excludes: list[str]) -> int | None:
        matcher = Matcher([*self.extra_excludes, *excludes])
        return sum(_scan_size(source_root, r, matcher) for r in roots)

    def _tar(
        self,
        kind: str,
        name: str,
        base: Path,
        roots: list[str],
        matcher: Matcher | None,
        size: int,
        on_progress: Any,
        title: str = "",
    ) -> TreeResult:
        result = TreeResult()
        ch = self.connection.ch
        ch.send_json({"op": kind, "category" if kind == "tree" else "name": name, "size": size, "title": title})

        def bytes_sent(n: int) -> None:
            if on_progress:
                on_progress(min(n / size, 1.0) if size else None, n, size, 0.0)

        def keep(info: tarfile.TarInfo) -> tarfile.TarInfo | None:
            if info.isdev() or info.isfifo():
                return None
            if matcher and matcher.excluded(info.name, info.isdir()):
                return None
            if info.isfile():
                result.files += 1
                result.bytes += info.size
            return info

        writer = p.ChannelWriter(ch, bytes_sent)
        with tarfile.open(fileobj=writer, mode="w|", format=tarfile.PAX_FORMAT) as tar:  # type: ignore[arg-type]
            for root in roots:
                path = base / root
                if os.path.lexists(path):
                    try:
                        tar.add(path, arcname=root, filter=keep)
                    except OSError:
                        result.partial = True
        writer.close()
        reply = ch.recv_json()
        result.ok = bool(reply.get("ok"))
        return result

    def put_tree(
        self, category: str, source_root: Path, roots: list[str], excludes: list[str], on_progress: Any = None
    ) -> TreeResult:
        size = self.estimate(category, source_root, roots, excludes) or 0
        return self._tar(
            "tree", category, source_root, roots, Matcher([*self.extra_excludes, *excludes]), size, on_progress
        )

    def put_dir(self, name: str, local_dir: Path) -> None:
        entries = sorted(os.listdir(local_dir))
        self._tar("dir", name, local_dir, entries, None, 0, None)

    def put_file(self, relpath: str, local_file: Path) -> None:
        self.connection.ch.send_json({"op": "file", "path": relpath})
        with open(local_file, "rb") as fh:
            self.connection.ch.send_file(fh)
        self.connection.ch.recv_json()

    def put_stream(self, relpath: str, command: list[str], runner: Runner) -> bool:
        self.connection.ch.send_json({"op": "stream", "path": relpath})
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=runner.env)
        assert proc.stdout is not None
        while chunk := proc.stdout.read(1 << 20):
            self.connection.ch.send_data(chunk)
        self.connection.ch.end_data()
        rc = proc.wait()
        self.connection.ch.recv_json()
        if rc != 0:
            self.drop_file(relpath)
        return rc == 0

    def drop_tree(self, category: str) -> None:
        self.connection.request({"op": "drop_tree", "category": category})

    def drop_file(self, relpath: str) -> None:
        self.connection.request({"op": "drop_file", "path": relpath})

    def commit(self, manifest: dict[str, Any]) -> None:
        manifest = dict(manifest)
        manifest["backend"] = "mirror"  # on the receiver it is an ordinary mirror copy
        self.connection.request({"op": "commit", "manifest": manifest})
