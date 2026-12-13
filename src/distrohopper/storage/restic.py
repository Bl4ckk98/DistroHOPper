"""restic backend: an encrypted, deduplicated repository with versions.

Works on any file system (NTFS and exFAT included) and over SFTP. Each
category is a restic snapshot tagged ``cat:<category>``; the lists, the
secure data and the manifest are one more snapshot tagged ``cat:meta``. A
run of the program is one meta snapshot, whose manifest names the category
snapshots of that moment: restoring an older version means picking an older
meta snapshot.

Next to the repository a small public file (``<copy>.json``) says whose copy
it is and when it was updated, so copies can be listed before the password
is typed. It holds no personal data beyond the computer and distribution names.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from distrohopper import APP_ID, FORMAT_VERSION, __version__
from distrohopper.core.files import read_json, write_json
from distrohopper.core.patterns import Matcher, to_restic
from distrohopper.core.runner import Result, Runner
from distrohopper.core.settings import Retention
from distrohopper.storage.base import CopyReader, CopyWriter, TreeResult, Version
from distrohopper.storage.merge import merge_tree
from distrohopper.storage.target import Target
from distrohopper.system.disks import free_space

ProgressFn = Callable[[float | None, int, int, float], None]

TAG = APP_ID
META = "meta"

# restic exit codes (0.17 and later)
RC_INCOMPLETE = 3  # some source files could not be read
RC_NO_REPO = 10
RC_LOCKED = 11
RC_WRONG_PASSWORD = 12


class ResticError(Exception):
    def __init__(self, message: str, rc: int = 1):
        super().__init__(message)
        self.rc = rc


class Restic:
    def __init__(self, binary: str, repo: str, runner: Runner, password: str = "", ssh_program: str = ""):
        self.binary = binary
        self.repo = repo
        self.runner = runner
        self.password = password
        self.ssh_program = ssh_program
        self._version: tuple[int, int, int] | None = None

    def version(self) -> tuple[int, int, int]:
        """The version of this restic, (0, 0, 0) if it cannot be read."""
        if self._version is None:
            from distrohopper.storage.restic_bin import version

            self._version = version(self.runner, self.binary) or (0, 0, 0)
        return self._version

    def env(self) -> dict[str, str]:
        env = {
            "RESTIC_REPOSITORY": self.repo,
            "RESTIC_PASSWORD": self.password,
            "RESTIC_PROGRESS_FPS": "2",
        }
        if self.ssh_program:
            # restic starts "ssh" by itself for sftp: let it find the one that knows the password.
            env["PATH"] = f"{os.path.dirname(self.ssh_program)}:{self.runner.env.get('PATH', os.defpath)}"
        return env

    def query(self, args: list[str], timeout: float | None = 600) -> Result:
        return self.runner.query([self.binary, *args], env=self.env(), timeout=timeout)

    def json(self, args: list[str], timeout: float | None = 600) -> Any:
        res = self.query([*args, "--json"], timeout=timeout)
        if not res.ok:
            raise ResticError(res.err.strip() or f"restic {args[0]} failed", res.rc)
        try:
            return json.loads(res.out or "null")
        except ValueError as exc:
            raise ResticError(f"unexpected restic output: {exc}") from exc

    def stream_json(self, args: list[str], on_message: Callable[[dict[str, Any]], None]) -> int:
        def on_line(line: str) -> None:
            line = line.strip()
            if line.startswith("{"):
                try:
                    on_message(json.loads(line))
                    return
                except ValueError:
                    pass
            self.runner._say(f"  {line}")

        return self.runner.stream([self.binary, "--json", *args], on_line, env=self.env(), mutate=False)

    # ------------------------------------------------------------ repository

    def status(self) -> str:
        """ "ok", "missing", "password", "locked" or "error"."""
        res = self.query(["cat", "config"], timeout=120)
        if res.ok:
            return "ok"
        err = res.err.lower()
        if res.rc == RC_NO_REPO or "does not exist" in err or "unable to open config file" in err:
            return "missing"
        if res.rc == RC_WRONG_PASSWORD or "wrong password" in err:
            return "password"
        if res.rc == RC_LOCKED or "locked" in err:
            return "locked"
        return "error"

    def init(self) -> None:
        res = self.runner.query([self.binary, "init"], env=self.env(), timeout=300)
        if not res.ok:
            raise ResticError(res.err.strip() or "restic init failed", res.rc)

    def snapshots(self, tags: list[str] | None = None) -> list[dict[str, Any]]:
        args = ["snapshots"]
        if tags:
            args += ["--tag", ",".join(tags)]
        data = self.json(args)
        return sorted(data or [], key=lambda s: s.get("time", ""))

    def latest(self, category: str, host: str = "") -> dict[str, Any] | None:
        snaps = [s for s in self.snapshots([f"cat:{category}"]) if not host or s.get("hostname") == host]
        return snaps[-1] if snaps else None

    def forget(self, retention: Retention) -> Result:
        """Retain complete copies, including unchanged categories referenced by their manifests.

        Applying retention independently to category snapshots can delete a category
        still referenced by a retained copy. Resolve the manifest graph before deleting.
        https://restic.readthedocs.io/en/stable/060_forget.html
        """
        if not retention.args():
            return Result(0)
        groups = self.json(
            ["forget", "--tag", f"{TAG},cat:{META}", "--group-by", "host", *retention.args(), "--dry-run"]
        )
        retained = [s for group in groups or [] for s in group.get("keep", [])]
        if not retained:
            raise ResticError("retention would leave no complete copy")
        protected = {s["id"] for s in retained}
        for snapshot in retained:
            manifest = self.json(["dump", snapshot["id"], f"{snapshot['paths'][0]}/manifest.json"])
            if not isinstance(manifest, dict) or "categories" not in manifest:
                raise ResticError("cannot read a retained manifest: no snapshots were removed")
            protected.update(v["snapshot"] for v in manifest.get("categories", {}).values() if v.get("snapshot"))
            protected.update(manifest.get("streams", {}).values())
        snapshots = self.snapshots([TAG])
        if any(not any(s["id"].startswith(ref) for s in snapshots) for ref in protected):
            raise ResticError("a retained copy references a missing snapshot: no snapshots were removed")
        obsolete = [
            s["id"]
            for s in snapshots
            if any(t.startswith(("cat:", "stream:")) for t in s.get("tags", []))
            and not any(s["id"].startswith(ref) for ref in protected)
        ]
        if not obsolete:
            return Result(0)
        return self.runner.run([self.binary, "forget", "--prune", *obsolete], env=self.env())

    def check(self, read_data_percent: int = 0) -> Result:
        args = [self.binary, "check"]
        if read_data_percent > 0:
            args += [f"--read-data-subset={read_data_percent}%"]
        return self.runner.query(args, env=self.env(), timeout=None)


def _iso_to_ts(text: str) -> float:
    from datetime import datetime

    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def public_info_path(target: Target, copy_dir: str) -> str:
    return f"{target.path.rstrip('/')}/{copy_dir}.json"


class ResticWriter(CopyWriter):
    backend = "restic"

    def __init__(
        self,
        target: Target,
        copy_dir: str,
        runner: Runner,
        binary: str,
        password: str,
        staging: Path,
        host: str,
        retention: Retention,
        extra_excludes: list[str] | None = None,
    ):
        self.target = target
        self.copy_dir = copy_dir
        self.root = target.join(copy_dir + ".restic")
        self.runner = runner
        self.restic = Restic(binary, self.root.restic_url(), runner, password, self.root.ssh_program)
        self.meta_dir = staging / "meta"
        self.host = host
        self.retention = retention
        self.extra_excludes = list(extra_excludes or [])
        self.snapshots: dict[str, dict[str, Any]] = {}
        self.streams: dict[str, str] = {}

    @property
    def encrypts_everything(self) -> bool:
        return True

    def open(self) -> dict[str, Any] | None:
        if not self.target.remote:
            Path(self.target.path).mkdir(parents=True, exist_ok=True)
        state = self.restic.status()
        if state == "missing":
            self.restic.init()
            state = self.restic.status()
        if state == "password":
            raise ResticError("wrong password", RC_WRONG_PASSWORD)
        if state == "locked":
            raise ResticError("the repository is locked by another operation", RC_LOCKED)
        elif state != "ok":
            raise ResticError("cannot open the repository")
        shutil.rmtree(self.meta_dir, ignore_errors=True)
        self.meta_dir.mkdir(parents=True)
        meta = self.restic.latest(META, self.host)
        if not meta:
            return None
        # Data not saved in this run (for example secrets in a scheduled copy)
        # stays valid: secure/ of the previous run is carried into the new one.
        self.runner.query(
            [
                self.restic.binary,
                "restore",
                f"{meta['id']}:{meta['paths'][0]}",
                "--target",
                str(self.meta_dir),
                "--include",
                "/secure",
            ],
            env=self.restic.env(),
            timeout=1800,
        )
        res = self.restic.query(["dump", meta["id"], f"{meta['paths'][0]}/manifest.json"])
        try:
            return json.loads(res.out) if res.ok else None
        except ValueError:
            return None

    def _backup(
        self, category: str, paths: list[str], exclude_patterns: list[str], on_progress: ProgressFn | None
    ) -> tuple[int, dict[str, Any]]:
        fd, exclude_file = tempfile.mkstemp(prefix="distrohopper-restic-", suffix=".txt")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("\n".join(exclude_patterns) + "\n")
        args = [
            "backup",
            "--host",
            self.host,
            "--tag",
            TAG,
            "--tag",
            f"cat:{category}",
            "--exclude-file",
            exclude_file,
            "--exclude-caches",
        ]
        parent = self.restic.latest(category, self.host)
        if parent:
            args += ["--parent", parent["id"]]
        args += ["--", *paths]
        summary: dict[str, Any] = {}

        def on_message(msg: dict[str, Any]) -> None:
            kind = msg.get("message_type")
            if kind == "status" and on_progress:
                total = int(msg.get("total_bytes") or 0)
                done = int(msg.get("bytes_done") or 0)
                on_progress(float(msg.get("percent_done") or 0), done, total, 0.0)
            elif kind == "summary":
                summary.update(msg)
            elif kind == "error":
                err = msg.get("error", {})
                self.runner._say(
                    f"  {msg.get('item', '')}: {err.get('message', err) if isinstance(err, dict) else err}"
                )

        try:
            rc = self.restic.stream_json(args, on_message)
        finally:
            os.unlink(exclude_file)
        return rc, summary

    def put_tree(
        self,
        category: str,
        source_root: Path,
        roots: list[str],
        excludes: list[str],
        on_progress: ProgressFn | None = None,
    ) -> TreeResult:
        paths = [str(source_root / r) for r in roots if (source_root / r).exists() or (source_root / r).is_symlink()]
        if not paths:
            return TreeResult(ok=True)
        patterns = to_restic([*self.extra_excludes, *excludes], str(source_root))
        rc, summary = self._backup(category, paths, patterns, on_progress)
        if rc not in (0, RC_INCOMPLETE) or not summary.get("snapshot_id"):
            return TreeResult(ok=False, message=f"restic backup exit code {rc}")
        self.snapshots[category] = {"snapshot": summary["snapshot_id"], "root": str(source_root)}
        return TreeResult(
            ok=True,
            partial=rc == RC_INCOMPLETE,
            files=int(summary.get("total_files_processed") or 0),
            bytes=int(summary.get("data_added") or 0),
        )

    def put_dir(self, name: str, local_dir: Path) -> None:
        dest = self.meta_dir / name
        shutil.rmtree(dest, ignore_errors=True)
        shutil.copytree(local_dir, dest, symlinks=True)

    def put_stream(self, relpath: str, command: list[str], runner: Runner) -> bool:
        args = [
            self.restic.binary,
            "backup",
            "--json",
            "--host",
            self.host,
            "--tag",
            TAG,
            "--tag",
            f"stream:{relpath}",
            "--stdin-from-command",
            "--stdin-filename",
            relpath.replace("/", "_"),
            "--",
            *command,
        ]
        summary: dict[str, Any] = {}

        def on_line(line: str) -> None:
            if line.startswith("{"):
                try:
                    msg = json.loads(line)
                except ValueError:
                    return
                if msg.get("message_type") == "summary":
                    summary.update(msg)

        rc = runner.stream(args, on_line, env=self.restic.env(), mutate=False)
        if rc == 0 and summary.get("snapshot_id"):
            self.streams[relpath] = summary["snapshot_id"]
            return True
        return False

    def put_file(self, relpath: str, local_file: Path) -> None:
        dest = self.meta_dir / relpath
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(local_file, dest)
        os.chmod(dest, 0o600)

    def estimate(self, category: str, source_root: Path, roots: list[str], excludes: list[str]) -> int | None:
        """Upper bound: restic stores only data it has not seen, so the real amount is usually smaller."""
        matcher = Matcher([*self.extra_excludes, *excludes])
        total = 0
        for root in roots:
            total += _scan_size(source_root, root, matcher)
        return total

    def commit(self, manifest: dict[str, Any]) -> None:
        for category, snap in self.snapshots.items():
            manifest.setdefault("categories", {}).setdefault(category, {}).update(snap)
        manifest.setdefault("streams", {}).update(self.streams)
        write_json(self.meta_dir / "manifest.json", manifest)
        rc, _summary = self._backup(META, [str(self.meta_dir)], [], None)
        if rc != 0:
            raise ResticError(f"restic could not save the manifest (exit code {rc})", rc)
        result = self.restic.forget(self.retention)
        if not result.ok:
            raise ResticError(result.err.strip() or "could not apply the retention policy", result.rc)
        info = {
            "format": FORMAT_VERSION,
            "program": __version__,
            "backend": "restic",
            "host": manifest.get("source", {}).get("host", self.host),
            "distro": manifest.get("source", {}).get("distro_name", ""),
            "updated": manifest.get("updated"),
            "repository": self.copy_dir + ".restic",
        }
        text = json.dumps(info, indent=2, ensure_ascii=False) + "\n"
        path = public_info_path(self.target, self.copy_dir)
        if self.target.remote:
            self.target.ssh(self.runner, ["sh", "-c", 'cat > "$1"', "sh", path], input=text)
        else:
            write_json(Path(path), info)

    def free_space(self) -> int | None:
        if self.target.remote:
            res = self.target.ssh(self.runner, ["df", "-PB1", self.target.path])
            try:
                return int(res.lines()[-1].split()[3])
            except (IndexError, ValueError):
                return None
        return free_space(self.target.path)[0]


def _scan_size(base: Path, root: str, matcher: Matcher) -> int:
    start = base / root
    if not start.exists():
        return 0
    if not start.is_dir() or start.is_symlink():
        try:
            return start.lstat().st_size
        except OSError:
            return 0
    total = 0
    for dirpath, dirnames, filenames in os.walk(start):
        rel_dir = os.path.relpath(dirpath, base)
        dirnames[:] = [d for d in dirnames if not matcher.excluded(f"{rel_dir}/{d}", True)]
        for f in filenames:
            if matcher.excluded(f"{rel_dir}/{f}", False):
                continue
            try:
                total += os.lstat(os.path.join(dirpath, f)).st_size
            except OSError:
                pass
    return total


class ResticReader(CopyReader):
    backend = "restic"

    def __init__(self, target: Target, copy_dir: str, runner: Runner, binary: str, staging: Path):
        self.target = target
        self.copy_dir = copy_dir
        self.root = target.join(copy_dir + ".restic")
        self.runner = runner
        self.restic = Restic(binary, self.root.restic_url(), runner, "", self.root.ssh_program)
        self.staging = staging
        self.manifest: dict[str, Any] = {}
        self._meta: dict[str, Any] | None = None

    @property
    def needs_password(self) -> bool:
        return True

    def unlock(self, password: str) -> bool:
        self.restic.password = password
        return self.restic.status() == "ok"

    def versions(self) -> list[Version]:
        out = []
        for s in self.restic.snapshots([f"cat:{META}"]):
            out.append(Version(id=s["id"], time=_iso_to_ts(s.get("time", ""))))
        return sorted(out, key=lambda v: v.time, reverse=True)

    def select_version(self, version_id: str) -> None:
        for s in self.restic.snapshots([f"cat:{META}"]):
            if s["id"] == version_id or s.get("short_id") == version_id:
                self._meta = s
                return
        raise ResticError(f"version {version_id} not found")

    def load(self, staging: Path) -> None:
        self.staging = staging
        meta = self._meta or (self.restic.snapshots([f"cat:{META}"]) or [None])[-1]
        if not meta:
            raise ResticError("the repository has no copy yet")
        self._meta = meta
        dest = staging / "meta"
        shutil.rmtree(dest, ignore_errors=True)
        dest.mkdir(parents=True)
        res = self.runner.query(
            [self.restic.binary, "restore", f"{meta['id']}:{meta['paths'][0]}", "--target", str(dest)],
            env=self.restic.env(),
            timeout=1800,
        )
        if not res.ok:
            raise ResticError(res.err.strip() or "cannot read the copy", res.rc)
        self.manifest = read_json(dest / "manifest.json", {}) or {}
        secure = dest / "secure"
        if secure.is_dir():
            os.chmod(secure, 0o700)

    @property
    def lists(self) -> Path:
        return self.staging / "meta" / "lists"

    @property
    def secure(self) -> Path:
        return self.staging / "meta" / "secure"

    def _snap(self, category: str) -> tuple[str, str]:
        info = self.categories().get(category) or {}
        if not info.get("snapshot") or not info.get("root"):
            raise ResticError(f"no data for {category}")
        return info["snapshot"], info["root"].rstrip("/")

    def _ls(self, snapshot: str, paths: list[str]) -> Iterator[dict[str, Any]]:
        res = self.runner.query(
            [self.restic.binary, "ls", "--json", snapshot, *paths], env=self.restic.env(), timeout=3600
        )
        for line in res.out.splitlines():
            try:
                node = json.loads(line)
            except ValueError:
                continue
            if node.get("struct_type") == "node" or node.get("message_type") == "node":
                yield node

    def get_tree(
        self,
        category: str,
        roots: list[str] | None,
        home: Path,
        excludes: list[str],
        backup_dir: Path,
        dry_run: bool,
        on_progress: ProgressFn | None = None,
    ) -> TreeResult:
        snapshot, src_root = self._snap(category)
        roots = [r.strip("/") for r in (roots or self.roots(category))]
        matcher = Matcher(excludes)
        if dry_run:
            result = TreeResult()
            paths = [f"{src_root}/{r}" for r in roots]
            for node in self._ls(snapshot, paths):
                if node.get("type") == "dir":
                    continue
                rel = node["path"][len(src_root) + 1 :]
                if matcher.excluded(rel, False):
                    continue
                result.files += 1
                result.bytes += int(node.get("size") or 0)
                if os.path.lexists(home / rel):
                    result.replaced += 1
            return result
        work = Path(tempfile.mkdtemp(prefix=f".restore-{category}-", dir=self.staging))
        try:
            args = ["restore", f"{snapshot}:{src_root}", "--target", str(work)]
            if self.restic.version() >= (0, 17, 0):
                # Only the user.* attributes, as rsync does for a normal user: the security.selinux labels
                # of a copy made on Fedora cannot be set on a system without SELinux, and each would be an error.
                args += ["--include-xattr", "user.*"]
            for r in roots:
                args += ["--include", f"/{r}"]
            errors: list[str] = []

            def on_message(msg: dict[str, Any]) -> None:
                kind = msg.get("message_type")
                if kind == "status" and on_progress:
                    total = int(msg.get("total_bytes") or 0)
                    done = int(msg.get("bytes_restored") or 0)
                    on_progress(float(msg.get("percent_done") or 0), done, total, 0.0)
                elif kind == "error":
                    errors.append(restore_error(msg, (src_root, str(work))))
                    self.runner._say(f"  restic: {errors[-1]}")

            rc = self.restic.stream_json(args, on_message)
            if rc == 0:
                return merge_tree(work, home, roots, backup_dir=backup_dir, excludes=matcher, move=True)
            if rc == 1 and errors and any(work.iterdir()):
                # Some files failed, the others are there: put back what was restored rather than nothing.
                result = merge_tree(work, home, roots, backup_dir=backup_dir, excludes=matcher, move=True)
                result.partial = True
                result.message = result.message or _restore_errors_text(errors)
                return result
            return TreeResult(ok=False, message=_restore_errors_text(errors) or f"restic restore exit code {rc}")
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def get_file(self, category: str, relpath: str, dest: Path) -> bool:
        try:
            snapshot, src_root = self._snap(category)
        except ResticError:
            return False
        res = self.runner.query([self.restic.binary, "dump", snapshot, f"{src_root}/{relpath}"], env=self.restic.env())
        if not res.ok:
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(res.out, encoding="utf-8")
        return True

    def get_stream(self, relpath: str, command: list[str], runner: Runner) -> bool:
        snapshot = (self.manifest.get("streams") or {}).get(relpath)
        if not snapshot:
            return False
        dump = shlex.join([self.restic.binary, "dump", snapshot, "/" + relpath.replace("/", "_")])
        return (
            runner.stream(["sh", "-o", "pipefail", "-c", f"{dump} | {shlex.join(command)}"], env=self.restic.env()) == 0
        )

    def tree_size(self, category: str, root: str) -> int | None:
        return None


def restore_error(msg: dict[str, Any], roots: tuple[str, ...] = ()) -> str:
    """One error of "restic restore --json" as text: the file, as a path of the home, and what went wrong.

    ``roots``: folders the path may start with (the folder of the snapshot, the temporary target).
    """
    err = msg.get("error")
    text = str((err.get("message") if isinstance(err, dict) else err) or "?").strip()
    item = str(msg.get("item") or "")
    for root in roots:
        root = root.rstrip("/")
        if root and item.startswith(root + "/"):
            item = item[len(root) :]
            break
    if item.startswith("/"):
        item = "~" + item
    return f"{item}: {text}" if item else text


def _restore_errors_text(errors: list[str]) -> str:
    if not errors:
        return ""
    more = f" (+{len(errors) - 1})" if len(errors) > 1 else ""
    return f"{errors[0]}{more}"


def read_public_info(target: Target, copy_dir: str, runner: Runner) -> dict[str, Any] | None:
    path = public_info_path(target, copy_dir)
    if target.remote:
        res = target.ssh(runner, ["cat", path])
        try:
            return json.loads(res.out) if res.ok else None
        except ValueError:
            return None
    return read_json(Path(path))
