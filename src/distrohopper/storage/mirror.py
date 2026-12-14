"""Mirror backend: the copy is a normal folder tree made with rsync, locally or over SSH.

The files can be browsed and opened without this program. After the first
run only the differences travel. Files changed or deleted since the previous
run are kept in versions/<date>/ for a few runs, so a mistake made on the
computer does not silently erase the good copy.

A mirror needs a file system with Linux permissions (ext4, btrfs, xfs...).
For NTFS, exFAT and FAT disks the restic backend is used instead.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from distrohopper.core.files import write_atomic
from distrohopper.core.patterns import Matcher, rsync_rules
from distrohopper.core.runner import Runner
from distrohopper.storage.base import CopyReader, CopyWriter, TreeResult
from distrohopper.storage.merge import merge_tree
from distrohopper.storage.target import Target
from distrohopper.system.disks import free_space

ProgressFn = Callable[[float | None, int, int, float], None]

# "  1,234,567  45%   10.52MB/s    0:00:10 (xfr#3, to-chk=10/20)"
_PROGRESS = re.compile(r"^\s*([\d,.]+)\s+(\d+)%\s+([\d.,]+)([kMGT]?B)/s")
_UNITS = {"B": 1, "kB": 1e3, "MB": 1e6, "GB": 1e9, "TB": 1e12}
_ITEM = re.compile(r"^([<>ch.*][fdLDS])([.+?cstpoguax]{9,11}|\*deleting) (.*)$")


def _stats_number(out: str, key: str) -> int:
    for line in out.splitlines():
        if line.startswith(key + ":"):
            digits = re.sub(r"[^\d]", "", line.split(":", 1)[1].split("(")[0])
            return int(digits or 0)
    return 0


def supports_xattrs(path: Path) -> bool:
    try:
        fd, name = tempfile.mkstemp(dir=path, prefix=".xattr-test-")
    except OSError:
        return False
    try:
        os.setxattr(name, "user.distrohopper", b"1")
        return True
    except OSError:
        return False
    finally:
        os.close(fd)
        os.unlink(name)


class _Rsync:
    """Shared rsync plumbing for the writer and the reader."""

    def __init__(self, runner: Runner, remote: Target | None):
        self.runner = runner
        self.remote = remote

    def base(self, xattrs: bool) -> list[str]:
        # No owners and groups: they are the user's anyway, and the numbers
        # differ between computers (a restore would fail to apply them).
        args = ["rsync", "-rlptHS"]
        if xattrs:
            args += ["-A", "-X"]
        if self.remote is not None and self.remote.remote:
            args += ["-e", self.remote.rsync_shell()]
        return args

    def run(
        self, args: list[str], on_progress: ProgressFn | None, items: list[str] | None = None, mutate: bool = True
    ) -> tuple[int, str]:
        lines: list[str] = []

        def on_line(line: str) -> None:
            m = _PROGRESS.match(line)
            if m:
                done = int(m.group(1).replace(",", "").replace(".", ""))
                pct = int(m.group(2))
                speed = float(m.group(3).replace(",", ".")) * _UNITS.get(m.group(4), 1)
                if on_progress:
                    on_progress(pct / 100, done, int(done * 100 / pct) if pct else 0, speed)
                return
            if items is not None and _ITEM.match(line):
                items.append(line)
                return
            lines.append(line)
            self.runner._say(f"  {line}")

        rc = self.runner.stream(args, on_line, carriage_return_splits=True, mutate=mutate)
        return rc, "\n".join(lines)


def _result(rc: int, output: str) -> TreeResult:
    if rc == 0:
        return TreeResult(ok=True)
    if rc in (23, 24):
        return TreeResult(ok=True, partial=True, message=output[-2000:])
    return TreeResult(ok=False, message=output[-2000:] or f"rsync exit code {rc}")


class MirrorWriter(CopyWriter):
    backend = "mirror"

    def __init__(
        self,
        target: Target,
        copy_dir: str,
        runner: Runner,
        keep_versions: int = 3,
        extra_excludes: list[str] | None = None,
    ):
        self.target = target
        self.root = target.join(copy_dir)
        self.runner = runner
        self.keep_versions = keep_versions
        self.extra_excludes = list(extra_excludes or [])
        self.stamp = time.strftime("%Y-%m-%d_%H%M%S")
        self.rsync = _Rsync(runner, self.root)
        self.xattrs = False

    # ------------------------------------------------------------ helpers

    def _sub(self, name: str) -> str:
        return f"{self.root.path}/{name}"

    def _rules_file(self, roots: list[str], excludes: list[str]) -> Path:
        fd, name = tempfile.mkstemp(prefix="distrohopper-rules-", suffix=".txt")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("\n".join(rsync_rules(roots, excludes, self.extra_excludes)) + "\n")
        return Path(name)

    # ------------------------------------------------------------ CopyWriter

    def open(self) -> dict[str, Any] | None:
        if self.root.remote:
            res = self.root.ssh(
                self.runner,
                [
                    "sh",
                    "-c",
                    'mkdir -p "$1" && chmod 700 "$1" && cat "$1/manifest.json" 2>/dev/null || true',
                    "sh",
                    self.root.path,
                ],
            )
            if not res.ok:
                raise OSError(res.err.strip() or f"cannot write to {self.root.display}")
            text = res.out
        else:
            path = Path(self.root.path)
            path.mkdir(parents=True, exist_ok=True)
            os.chmod(path, 0o700)
            self.xattrs = supports_xattrs(path)
            try:
                text = (path / "manifest.json").read_text(encoding="utf-8")
            except OSError:
                text = ""
        try:
            return json.loads(text) if text.strip() else None
        except ValueError:
            return None

    def _tree_args(self, category: str, source_root: Path, rules: Path) -> list[str]:
        dest = self.root.rsync_path(f"data/{category}") + "/"
        return [
            *self.rsync.base(self.xattrs),
            "--delete",
            "--delete-excluded",
            f"--filter=merge {rules}",
            f"{source_root}/",
            dest,
        ]

    def put_tree(
        self,
        category: str,
        source_root: Path,
        roots: list[str],
        excludes: list[str],
        on_progress: ProgressFn | None = None,
    ) -> TreeResult:
        if not self.root.remote:
            Path(self._sub(f"data/{category}")).mkdir(parents=True, exist_ok=True)
        else:
            self.root.ssh(self.runner, ["mkdir", "-p", self._sub(f"data/{category}")])
        rules = self._rules_file(roots, excludes)
        try:
            args = self._tree_args(category, source_root, rules)
            args[-2:-2] = [
                "--info=progress2",
                "--no-inc-recursive",
                "--backup",
                f"--backup-dir={self._sub(f'versions/{self.stamp}/{category}')}",
            ]
            rc, out = self.rsync.run(args, on_progress)
        finally:
            rules.unlink(missing_ok=True)
        return _result(rc, out)

    def estimate(self, category: str, source_root: Path, roots: list[str], excludes: list[str]) -> int | None:
        if not self.runner.which("rsync"):
            return None
        rules = self._rules_file(roots, excludes)
        try:
            args = self._tree_args(category, source_root, rules)
            args[-2:-2] = ["-n", "--stats"]
            res = self.runner.query(args, timeout=3600)
        finally:
            rules.unlink(missing_ok=True)
        if res.rc not in (0, 23, 24):
            return None
        return _stats_number(res.out, "Total transferred file size")

    def put_dir(self, name: str, local_dir: Path) -> None:
        if self.root.remote:
            self.root.ssh(self.runner, ["mkdir", "-p", self._sub(name)])
            args = [*self.rsync.base(False), "--delete", f"{local_dir}/", self.root.rsync_path(name) + "/"]
            rc, out = self.rsync.run(args, None)
            if rc != 0:
                raise OSError(out or f"rsync exit code {rc}")
            return
        dest = Path(self._sub(name))
        tmp = dest.with_name(f".{name}.new")
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.copytree(local_dir, tmp, symlinks=True)
        old = dest.with_name(f".{name}.old")
        shutil.rmtree(old, ignore_errors=True)
        if dest.exists():
            os.rename(dest, old)
        os.rename(tmp, dest)
        shutil.rmtree(old, ignore_errors=True)

    def put_file(self, relpath: str, local_file: Path) -> None:
        if self.root.remote:
            parent = self._sub(relpath).rsplit("/", 1)[0]
            self.root.ssh(self.runner, ["mkdir", "-p", parent])
            args = [*self.rsync.base(False), "--chmod=F600", str(local_file), self.root.rsync_path(relpath)]
            rc, out = self.rsync.run(args, None)
            if rc != 0:
                raise OSError(out or f"rsync exit code {rc}")
            return
        dest = Path(self._sub(relpath))
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(dest.parent, 0o700)
        tmp = dest.with_name(f".{dest.name}.new")
        shutil.copyfile(local_file, tmp)
        os.chmod(tmp, 0o600)
        os.replace(tmp, dest)

    def put_stream(self, relpath: str, command: list[str], runner: Runner) -> bool:
        dest = self._sub(relpath)
        if self.root.remote:
            self.root.ssh(self.runner, ["mkdir", "-p", dest.rsplit("/", 1)[0]])
            remote = (
                f"cat > {shlex.quote(dest + '.partial')} && mv -f {shlex.quote(dest + '.partial')} {shlex.quote(dest)}"
            )
            script = f"{shlex.join(command)} | {shlex.join([*self.root.ssh_args(), self.root.ssh_host, remote])}"
            return runner.stream(["sh", "-o", "pipefail", "-c", script]) == 0
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        script = f"{shlex.join(command)} > {shlex.quote(dest + '.partial')} && mv -f {shlex.quote(dest + '.partial')} {shlex.quote(dest)}"
        ok = runner.stream(["sh", "-o", "pipefail", "-c", script]) == 0
        if not ok:
            Path(dest + ".partial").unlink(missing_ok=True)
        return ok

    def drop_tree(self, category: str) -> None:
        if self.root.remote:
            self.root.ssh(self.runner, ["rm", "-rf", "--", self._sub(f"data/{category}")])
        else:
            shutil.rmtree(self._sub(f"data/{category}"), ignore_errors=True)

    def drop_file(self, relpath: str) -> None:
        if self.root.remote:
            self.root.ssh(self.runner, ["rm", "-f", "--", self._sub(relpath)])
        else:
            Path(self._sub(relpath)).unlink(missing_ok=True)

    def commit(self, manifest: dict[str, Any]) -> None:
        text = json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
        if self.root.remote:
            res = self.root.ssh(
                self.runner,
                [
                    "sh",
                    "-c",
                    'cat > "$1/.manifest.json.new" && mv -f "$1/.manifest.json.new" "$1/manifest.json"',
                    "sh",
                    self.root.path,
                ],
                input=text,
            )
            if not res.ok:
                raise OSError(res.err.strip() or "cannot write the manifest")
        else:
            write_atomic(Path(self._sub("manifest.json")), text)
        self._prune_versions()

    def _prune_versions(self) -> None:
        if self.root.remote:
            script = (
                'cd "$1/versions" 2>/dev/null || exit 0; ls -1 | sort -r | tail -n +"$(($2 + 1))" | '
                'while read -r d; do rm -rf -- "$d"; done'
            )
            self.root.ssh(self.runner, ["sh", "-c", script, "sh", self.root.path, str(self.keep_versions)])
            return
        versions = Path(self._sub("versions"))
        if not versions.is_dir():
            return
        for old in sorted((p for p in versions.iterdir() if p.is_dir()), reverse=True)[self.keep_versions :]:
            shutil.rmtree(old, ignore_errors=True)

    def free_space(self) -> int | None:
        if self.root.remote:
            res = self.root.ssh(self.runner, ["df", "-PB1", self.target.path])
            try:
                return int(res.lines()[-1].split()[3])
            except (IndexError, ValueError):
                return None
        return free_space(self.target.path)[0]


class MirrorReader(CopyReader):
    backend = "mirror"

    def __init__(self, root: Target, runner: Runner):
        self.target = root
        self.runner = runner
        self.manifest: dict[str, Any] = {}
        self._lists = Path()
        self._secure = Path()
        self.rsync = _Rsync(runner, root)

    def load(self, staging: Path) -> None:
        if self.target.remote:
            res = self.target.ssh(self.runner, ["cat", f"{self.target.path}/manifest.json"])
            if not res.ok:
                raise OSError(res.err.strip() or "cannot read the copy")
            self.manifest = json.loads(res.out)
            for name in ("lists", "secure"):
                local = staging / name
                local.mkdir(parents=True, exist_ok=True)
                args = [*self.rsync.base(False), self.target.rsync_path(name) + "/", f"{local}/"]
                self.rsync.run(args, None, mutate=False)
            self._lists, self._secure = staging / "lists", staging / "secure"
        else:
            root = Path(self.target.path)
            self.manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
            self._lists, self._secure = root / "lists", root / "secure"

    @property
    def lists(self) -> Path:
        return self._lists

    @property
    def secure(self) -> Path:
        return self._secure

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
        src_path = f"{self.target.path}/data/{category}"
        if not self.runner.which("rsync"):
            if self.target.remote:
                return TreeResult(ok=False, message="rsync is needed to restore from a remote copy")

            def progress(files: int, size: int) -> None:
                if on_progress:
                    on_progress(None, size, 0, 0.0)

            return merge_tree(
                Path(src_path),
                home,
                roots,
                backup_dir=backup_dir,
                excludes=Matcher(excludes),
                dry_run=dry_run,
                on_progress=progress,
            )
        roots = roots or self.roots(category) or [""]
        fd, name = tempfile.mkstemp(prefix="distrohopper-rules-", suffix=".txt")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            if roots == [""]:
                fh.write("\n".join(f"- {p}" for p in excludes) + "\n")
            else:
                fh.write("\n".join(rsync_rules(roots, excludes)) + "\n")
        items: list[str] = []
        try:
            args = [
                *self.rsync.base(supports_xattrs(home)),
                "-i",
                f"--filter=merge {name}",
                "--backup",
                f"--backup-dir={backup_dir}",
            ]
            if dry_run:
                args.append("-n")
            else:
                args += ["--info=progress2", "--no-inc-recursive"]
            args += [self.target.rsync_path(f"data/{category}") + "/", f"{home}/"]
            rc, out = self.rsync.run(args, on_progress, items=items, mutate=False)
        finally:
            os.unlink(name)
        res = _result(rc, out)
        for line in items:
            m = _ITEM.match(line)
            if not m or m.group(1)[1] != "f":
                continue
            res.files += 1
            if "+++++++++" not in m.group(2):
                res.replaced += 1
        return res

    def get_file(self, category: str, relpath: str, dest: Path) -> bool:
        src = f"{self.target.path}/data/{category}/{relpath}"
        if self.target.remote:
            res = self.target.ssh(self.runner, ["cat", src])
            if not res.ok:
                return False
            write_atomic(dest, res.out)
            return True
        try:
            shutil.copy2(src, dest)
            return True
        except OSError:
            return False

    def get_stream(self, relpath: str, command: list[str], runner: Runner) -> bool:
        src = f"{self.target.path}/{relpath}"
        if self.target.remote:
            reader = shlex.join([*self.target.ssh_args(), self.target.ssh_host, shlex.join(["cat", src])])
        else:
            reader = shlex.join(["cat", src])
        return runner.stream(["sh", "-o", "pipefail", "-c", f"{reader} | {shlex.join(command)}"]) == 0

    def has_stream(self, relpath: str) -> bool:
        if self.target.remote:
            return self.target.ssh(self.runner, ["test", "-f", f"{self.target.path}/{relpath}"]).ok
        return Path(self.target.path, relpath).is_file()

    def missing_roots(self, category: str, roots: list[str]) -> set[str]:
        base = f"{self.target.path}/data/{category}"
        if not roots:
            return set()
        if self.target.remote:
            script = 'cd "$1" || exit 0; shift; for p; do [ -e "$p" ] || [ -L "$p" ] || printf "%s\\n" "$p"; done'
            res = self.target.ssh(self.runner, ["sh", "-c", script, "sh", base, *roots])
            return set(res.out.splitlines()) & set(roots) if res.ok else set()
        if not os.path.isdir(base):
            return set()
        return {r for r in roots if not os.path.lexists(os.path.join(base, r))}

    def tree_size(self, category: str, root: str) -> int | None:
        if self.target.remote:
            return None
        from distrohopper.core.files import dir_size

        p = Path(self.target.path) / "data" / category / root
        return dir_size(p) if p.exists() or p.is_symlink() else None
