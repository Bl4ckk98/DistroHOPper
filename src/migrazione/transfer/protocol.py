"""Direct transfer between two computers: pairing, authentication and framing.

Security model
--------------
The receiving computer makes a throw-away TLS certificate and shows a code
of 12 characters (60 bits). The sending computer connects with TLS without
trusting any authority, then both sides prove they know the code: each
sends an HMAC over the other's random nonce, with a key derived by scrypt
from the code *and the certificate fingerprint as seen by that side*.

A machine in the middle shows its own certificate, so the two sides derive
different keys and the proofs fail; guessing the code offline is slowed by
scrypt, and the receiver accepts only a few wrong attempts. The code is
valid for one session.

Framing
-------
Every frame is ``type (1 byte) + length (4 bytes, big endian) + payload``:
``J`` a JSON object, ``D`` a chunk of data, ``E`` the end of a data stream.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import socket
import ssl
import struct
from collections.abc import Iterator
from typing import Any, BinaryIO

PORT = 47810
DISCOVERY_PORT = 47811
VERSION = 1
MAGIC = "migrazione-linux"
_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford base32: no I, L, O, U
_CHUNK = 1 << 20


class ProtocolError(Exception):
    pass


class AuthFailed(ProtocolError):
    pass


def new_code() -> str:
    raw = "".join(secrets.choice(_ALPHABET) for _ in range(12))
    return f"{raw[0:4]}-{raw[4:8]}-{raw[8:12]}"


def normalize_code(code: str) -> str:
    table = str.maketrans({"I": "1", "L": "1", "O": "0", "U": "V"})
    return "".join(c for c in code.upper().translate(table) if c in _ALPHABET)


def fingerprint(der: bytes) -> str:
    return hashlib.sha256(der).hexdigest()


def derive_key(code: str, server_fp: str) -> bytes:
    return hashlib.scrypt(
        normalize_code(code).encode(), salt=f"{MAGIC}/{VERSION}/{server_fp}".encode(), n=1 << 14, r=8, p=1, dklen=32
    )


def proof(key: bytes, role: str, a: str, b: str) -> str:
    return hmac.new(key, f"{role}|{a}|{b}".encode(), hashlib.sha256).hexdigest()


def make_certificate(folder: str) -> tuple[str, str]:
    """A self-signed certificate for one session, made with openssl."""
    import subprocess

    key, cert = os.path.join(folder, "key.pem"), os.path.join(folder, "cert.pem")
    res = subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:prime256v1",
            "-nodes",
            "-keyout",
            key,
            "-out",
            cert,
            "-days",
            "2",
            "-subj",
            f"/CN={MAGIC}",
        ],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise ProtocolError("openssl could not create the session certificate: " + res.stderr.strip())
    os.chmod(key, 0o600)
    return cert, key


def server_context(cert: str, key: str) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cert, key)
    return ctx


def client_context() -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE  # trust comes from the code, see the module docstring
    return ctx


class Channel:
    """Frames over a connected socket."""

    def __init__(self, sock: socket.socket):
        self.sock = sock
        self.sent = 0
        self.received = 0

    def _send(self, kind: bytes, payload: bytes) -> None:
        self.sock.sendall(kind + struct.pack(">I", len(payload)) + payload)
        self.sent += len(payload)

    def _recv_exact(self, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = self.sock.recv(min(n - len(buf), _CHUNK))
            if not chunk:
                raise ProtocolError("connection closed")
            buf.extend(chunk)
        return bytes(buf)

    def recv_frame(self) -> tuple[bytes, bytes]:
        head = self._recv_exact(5)
        kind, length = head[:1], struct.unpack(">I", head[1:])[0]
        if length > 64 * _CHUNK:
            raise ProtocolError("frame too large")
        payload = self._recv_exact(length) if length else b""
        self.received += len(payload)
        return kind, payload

    def send_json(self, obj: dict[str, Any]) -> None:
        self._send(b"J", json.dumps(obj, ensure_ascii=False).encode())

    def recv_json(self) -> dict[str, Any]:
        kind, payload = self.recv_frame()
        if kind != b"J":
            raise ProtocolError(f"expected a message, got {kind!r}")
        data = json.loads(payload)
        if not isinstance(data, dict):
            raise ProtocolError("bad message")
        if data.get("error"):
            raise ProtocolError(str(data["error"]))
        return data

    def send_data(self, chunk: bytes) -> None:
        if chunk:
            self._send(b"D", chunk)

    def end_data(self) -> None:
        self._send(b"E", b"")

    def send_file(self, fh: BinaryIO) -> None:
        while chunk := fh.read(_CHUNK):
            self.send_data(chunk)
        self.end_data()

    def data_chunks(self) -> Iterator[bytes]:
        while True:
            kind, payload = self.recv_frame()
            if kind == b"E":
                return
            if kind != b"D":
                raise ProtocolError(f"expected data, got {kind!r}")
            yield payload


class ChannelWriter:
    """A write-only file object that sends what is written as data frames (for tarfile)."""

    def __init__(self, channel: Channel, on_bytes: Any = None):
        self.channel = channel
        self.buffer = bytearray()
        self.on_bytes = on_bytes
        self.total = 0

    def write(self, data: bytes) -> int:
        self.buffer.extend(data)
        if len(self.buffer) >= _CHUNK:
            self.flush()
        return len(data)

    def flush(self) -> None:
        if self.buffer:
            self.channel.send_data(bytes(self.buffer))
            self.total += len(self.buffer)
            if self.on_bytes:
                self.on_bytes(self.total)
            self.buffer.clear()

    def close(self) -> None:
        self.flush()
        self.channel.end_data()


class ChannelReader:
    """A read-only file object over incoming data frames (for tarfile and files)."""

    def __init__(self, channel: Channel, on_bytes: Any = None):
        self.chunks = channel.data_chunks()
        self.pending = b""
        self.done = False
        self.on_bytes = on_bytes
        self.total = 0

    def read(self, n: int = -1) -> bytes:
        while not self.done and (n < 0 or len(self.pending) < n):
            try:
                chunk = next(self.chunks)
            except StopIteration:
                self.done = True
                break
            self.pending += chunk
            self.total += len(chunk)
            if self.on_bytes:
                self.on_bytes(self.total)
        if n < 0:
            out, self.pending = self.pending, b""
        else:
            out, self.pending = self.pending[:n], self.pending[n:]
        return out

    def drain(self) -> None:
        while self.read(_CHUNK):
            pass


def announce_payload(host: str, distro: str, port: int, fp: str) -> bytes:
    return json.dumps(
        {"app": MAGIC, "v": VERSION, "host": host, "distro": distro, "port": port, "fp": fp[:16]}
    ).encode()


def parse_announce(data: bytes) -> dict[str, Any] | None:
    try:
        msg = json.loads(data)
    except ValueError:
        return None
    if not isinstance(msg, dict) or msg.get("app") != MAGIC or msg.get("v") != VERSION:
        return None
    if not isinstance(msg.get("port"), int):
        return None
    return msg
