"""Computers reachable by SSH that the user saved, to pick them when making or restoring a copy.

A server is saved only after a check: it can be logged in to, its folder can be
written, and it has what both kinds of copy need (rsync for the mirror, SFTP
for restic). The address is kept here; a password goes in the keyring
(``keyring.host_key``).
"""

from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass, fields

from distrohopper.core.files import read_json, write_json
from distrohopper.core.paths import AppPaths


@dataclass
class Host:
    id: str
    name: str
    address: str  # as Target writes it: ssh://user@server:port/folder
    password: bool = False  # a password for it is kept in the keyring
    checked: float = 0.0  # when the last successful check ran
    rsync: bool = False
    sftp: bool = False

    @staticmethod
    def new_id(name: str) -> str:
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:30] or "server"
        return f"{slug}-{int(time.time() * 1000) % 10**8}"


class HostStore:
    def __init__(self, paths: AppPaths):
        self.file = paths.config / "hosts.json"

    def all(self) -> list[Host]:
        known = {f.name for f in fields(Host)}
        out = []
        for raw in read_json(self.file, []) or []:
            if isinstance(raw, dict) and raw.get("id") and raw.get("address"):
                out.append(Host(**{k: v for k, v in raw.items() if k in known}))
        return sorted(out, key=lambda h: h.name.casefold())

    def get(self, host_id: str) -> Host | None:
        return next((h for h in self.all() if h.id == host_id), None)

    def save(self, host: Host) -> None:
        hosts = [h for h in self.all() if h.id != host.id] + [host]
        write_json(self.file, [asdict(h) for h in hosts], mode=0o600)

    def delete(self, host_id: str) -> None:
        write_json(self.file, [asdict(h) for h in self.all() if h.id != host_id], mode=0o600)
