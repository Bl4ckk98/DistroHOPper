"""The storage interface used by the modules.

A *copy* is everything saved from one computer, at one target. Modules only
see these two classes; how the bytes are stored (a browsable mirror made
with rsync, or a restic repository) is the backend's business.

Layout inside a copy (the same paths in both backends)::

    manifest.json        what is in the copy, from which system
    lists/               what was installed and configured (JSON and a few raw files)
    data/<category>/     files from the home, with their paths relative to the home
    secure/<name>.tar    data readable only by the administrator (encrypted with gpg in a mirror)
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from distrohopper import APP_ID, FORMAT_VERSION, LEGACY_ID, __version__
from distrohopper.storage.target import Target

COPY_PREFIX = f"{APP_ID}-"
COPY_PREFIXES = (COPY_PREFIX, f"{LEGACY_ID}-")


def copy_name(host: str) -> str:
    safe = "".join(c if c.isalnum() or c in "-_." else "-" for c in host) or "computer"
    return f"{COPY_PREFIX}{safe}"


@dataclass
class TreeResult:
    ok: bool = True
    partial: bool = False  # some files could not be read or written
    files: int = 0
    bytes: int = 0
    replaced: int = 0  # restore: files that existed and were moved aside
    message: str = ""


@dataclass
class Version:
    """A point in time that can be restored (a restic snapshot, or the mirror's current state)."""

    id: str
    time: float
    categories: list[str] = field(default_factory=list)
    size: int = 0


def new_manifest(source: dict[str, Any], backend: str) -> dict[str, Any]:
    now = time.time()
    return {
        "format": FORMAT_VERSION,
        "program": __version__,
        "created": now,
        "updated": now,
        "backend": backend,
        "source": source,
        "categories": {},
        "secure": {},
    }


class CopyWriter(ABC):
    backend: str
    target: Target
    root: Target  # the copy itself (target joined with the copy name)

    @abstractmethod
    def open(self) -> dict[str, Any] | None:
        """Prepare the copy for writing. Returns the existing manifest, if any."""

    @abstractmethod
    def put_tree(
        self, category: str, source_root: Path, roots: list[str], excludes: list[str], on_progress: Any = None
    ) -> TreeResult:
        """Save ``roots`` (paths relative to ``source_root``) as data/<category>/."""

    @abstractmethod
    def put_dir(self, name: str, local_dir: Path) -> None:
        """Save a small local folder (the lists) at <name>/ in the copy, replacing it."""

    @abstractmethod
    def put_file(self, relpath: str, local_file: Path) -> None:
        """Save one file (for example secure/secrets.tar.gpg), replacing it. Other files stay."""

    @abstractmethod
    def put_stream(self, relpath: str, command: list[str], runner: Any) -> bool:
        """Save the output of ``command`` (for example ``podman save``) as one file, without a local copy."""

    def drop_tree(self, category: str) -> None:  # noqa: B027 - nothing to do for backends with snapshots
        """Remove data/<category>/ (when that data moved elsewhere, for example into an encrypted file)."""

    def drop_file(self, relpath: str) -> None:  # noqa: B027
        """Remove one file of the copy if it exists."""

    @abstractmethod
    def estimate(self, category: str, source_root: Path, roots: list[str], excludes: list[str]) -> int | None:
        """Bytes that a put_tree would write now. None when it cannot be known."""

    @abstractmethod
    def commit(self, manifest: dict[str, Any]) -> None:
        """Write the manifest; drop versions beyond the retention."""

    @property
    def encrypts_everything(self) -> bool:
        return False

    def free_space(self) -> int | None:
        return None


class CopyReader(ABC):
    backend: str
    target: Target
    manifest: dict[str, Any]

    @property
    def needs_password(self) -> bool:
        return False

    def unlock(self, password: str) -> bool:
        return True

    @abstractmethod
    def load(self, staging: Path) -> None:
        """Read the manifest and bring lists/ and secure/ into ``staging``."""

    @property
    @abstractmethod
    def lists(self) -> Path:
        """Local folder with the lists of the copy (after load)."""

    @property
    @abstractmethod
    def secure(self) -> Path:
        """Local folder with secure/ (after load)."""

    def categories(self) -> dict[str, Any]:
        return dict(self.manifest.get("categories") or {})

    def has_tree(self, category: str) -> bool:
        return category in self.categories()

    def roots(self, category: str) -> list[str]:
        return list((self.categories().get(category) or {}).get("roots") or [])

    def missing_roots(self, category: str, roots: list[str]) -> set[str]:
        """Roots the manifest lists but the copy does not hold.

        Older copies listed the large items the user had left out. Empty when the
        backend cannot tell without reading the whole copy.
        """
        return set()

    @abstractmethod
    def get_tree(
        self,
        category: str,
        roots: list[str] | None,
        home: Path,
        excludes: list[str],
        backup_dir: Path,
        dry_run: bool,
        on_progress: Any = None,
    ) -> TreeResult:
        """Put data/<category>/ (only ``roots`` if given) into ``home``.

        Files that would be replaced are moved into ``backup_dir`` first.
        With ``dry_run`` nothing changes and the result counts what would.
        """

    @abstractmethod
    def get_file(self, category: str, relpath: str, dest: Path) -> bool:
        """Extract one file of data/<category>/ (for example the old .bashrc) to ``dest``."""

    @abstractmethod
    def get_stream(self, relpath: str, command: list[str], runner: Any) -> bool:
        """Feed a file saved with put_stream to the input of ``command`` (for example ``podman load``)."""

    def has_stream(self, relpath: str) -> bool:
        return relpath in (self.manifest.get("streams") or {})

    def encrypted_parts(self) -> list[str]:
        """Files of secure/ protected by a password (mirror backend)."""
        return sorted(
            k for k, v in (self.manifest.get("secure") or {}).items() if isinstance(v, dict) and v.get("encrypted")
        )

    def versions(self) -> list[Version]:
        return []

    def select_version(self, version_id: str) -> None:  # noqa: B027 - optional for backends without versions
        """Restore from an older version instead of the latest."""
