"""Terminal and shell: merging .bashrc and friends, aliases and tools the old distribution enabled."""

from __future__ import annotations

import difflib
import re
import shlex
import shutil
from pathlib import Path

from distrohopper.core.i18n import _
from distrohopper.core.model import Default, Group, Item, Section
from distrohopper.core.runner import read_text
from distrohopper.engine.context import BREW_PREFIX, RunContext
from distrohopper.modules.base import Module
from distrohopper.modules.lists import shell_snapshot
from distrohopper.storage.base import CopyReader

SHELL_FILES = (".bashrc", ".bash_profile", ".profile", ".zshrc", ".config/fish/config.fish")
BLOCK_START = "# >>> DistroHOPper >>>"
BLOCK_END = "# <<< DistroHOPper <<<"
# Blocks written by the program under its former name (version 2 and early version 3).
STARTS = (BLOCK_START, "# >>> Migrazione Linux >>>")
ENDS = (BLOCK_END, "# <<< Migrazione Linux <<<")

INIT = {
    ("starship", "bash"): 'command -v starship >/dev/null && eval "$(starship init bash)"',
    ("starship", "zsh"): 'command -v starship >/dev/null && eval "$(starship init zsh)"',
    ("starship", "fish"): "type -q starship; and starship init fish | source",
    ("atuin", "bash"): 'command -v atuin >/dev/null && eval "$(atuin init bash)"',
    ("atuin", "zsh"): 'command -v atuin >/dev/null && eval "$(atuin init zsh)"',
    ("atuin", "fish"): "type -q atuin; and atuin init fish | source",
    ("zoxide", "bash"): 'command -v zoxide >/dev/null && eval "$(zoxide init bash)"',
    ("zoxide", "zsh"): 'command -v zoxide >/dev/null && eval "$(zoxide init zsh)"',
    ("zoxide", "fish"): "type -q zoxide; and zoxide init fish | source",
    ("direnv", "bash"): 'command -v direnv >/dev/null && eval "$(direnv hook bash)"',
    ("direnv", "zsh"): 'command -v direnv >/dev/null && eval "$(direnv hook zsh)"',
    ("direnv", "fish"): "type -q direnv; and direnv hook fish | source",
    ("fzf", "bash"): 'command -v fzf >/dev/null && eval "$(fzf --bash 2>/dev/null)"',
    ("fzf", "zsh"): 'command -v fzf >/dev/null && eval "$(fzf --zsh 2>/dev/null)"',
    ("fzf", "fish"): "type -q fzf; and fzf --fish 2>/dev/null | source",
}

_SOURCE = re.compile(r"^\s*(\.|source)\s+(/(etc|usr)/[^\s;]+)\s*$")
_ALIAS = re.compile(r"^alias ([^=]+)=(.*)$")


def added_lines(base: str, mine: str) -> list[str]:
    """Lines of ``mine`` that are not in ``base`` (what the user wrote on top of the default file)."""
    a, b = base.splitlines(), mine.splitlines()
    out: list[str] = []
    for tag, _i1, _i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag in ("insert", "replace"):
            out += b[j1:j2]
    return out


def strip_block(lines: list[str]) -> list[str]:
    out, inside = [], False
    for line in lines:
        if line.startswith(STARTS):
            inside = True
            continue
        if line.startswith(ENDS):
            inside = False
            continue
        if not inside:
            out.append(line)
    return out


def drop_missing_sources(lines: list[str]) -> list[str]:
    """Remove lines that load system files missing here (". /etc/bashrc" exists only on Fedora)."""
    out = []
    for line in lines:
        m = _SOURCE.match(line)
        if m and not Path(m.group(2)).exists():
            continue
        out.append(line)
    return out


def write_block(path: Path, content: str, origin: str) -> None:
    current = strip_block(read_text(path).splitlines()) if path.exists() else []
    text = "\n".join(current).rstrip("\n")
    block = f"\n\n{BLOCK_START}\n# {origin}\n{content.strip()}\n{BLOCK_END}\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text((text + block).lstrip("\n"), encoding="utf-8")


def _bash_ok(ctx: RunContext, text: str) -> bool:
    return not ctx.runner.which("bash") or ctx.runner.query(["bash", "-n"], input=text).ok


def add_brew_to_shell(ctx: RunContext) -> None:
    if Path("/etc/profile.d/brew.sh").exists():
        return
    brew = BREW_PREFIX / "bin/brew"
    shell = Path(ctx.system.login_shell).name
    for f in (ctx.home / ".bashrc", ctx.home / ".zshrc", ctx.home / ".config/fish/config.fish"):
        if f.name == ".zshrc" and not f.exists() and shell != "zsh":
            continue
        if f.name == "config.fish" and not f.exists() and shell != "fish":
            continue
        if "brew shellenv" in read_text(f):
            continue
        f.parent.mkdir(parents=True, exist_ok=True)
        line = (
            f"test -x {brew}; and {brew} shellenv | source"
            if f.suffix == ".fish"
            else f'[ -x {brew} ] && eval "$({brew} shellenv)"'
        )
        with open(f, "a", encoding="utf-8") as fh:
            fh.write(f"\n# Homebrew (added by DistroHOPper)\n{line}\n")


class ShellModule(Module):
    id = "shell"
    group = Group.APPS
    restore_order = 40

    def title(self) -> str:
        return _("Terminal and shell")

    def description(self) -> str:
        return _(
            ".bashrc and similar files, aliases and terminal tools. Merging keeps the defaults of this "
            "distribution and adds your own lines."
        )

    def _old_file(self, ctx: RunContext, copy: CopyReader, rel: str) -> str | None:
        dest = ctx.user_tmp("shell") / rel.replace("/", "_")
        return read_text(dest) if copy.get_file("config", rel, dest) else None

    def _user_text(self, ctx: RunContext, copy: CopyReader) -> str:
        return "\n".join(
            t
            for rel in (".bashrc", ".bash_aliases", ".bash_profile", ".profile")
            if (t := self._old_file(ctx, copy, rel))
        )

    def restore_inventory(self, ctx: RunContext, copy: CopyReader) -> Section | None:
        section = self.section()
        src = copy.manifest.get("source") or {}
        cross = src.get("distro_id") != ctx.system.distro_id
        if copy.has_tree("config") and cross:
            for rel in SHELL_FILES:
                here = ctx.home / rel
                if not here.is_file():
                    continue
                old = self._old_file(ctx, copy, rel)
                if old is None or old == read_text(here):
                    continue
                base = read_text(ctx.lists / "skel" / rel) or read_text(here)
                n = sum(1 for line in added_lines(base, old) if line.strip())
                section.add(
                    Item(
                        f"merge:{rel}",
                        _("~/{file}: keep the one of this system and add your {n} lines").format(file=rel, n=n),
                        None,
                        Default.ON,
                        _("Without this item the file is replaced with the one of the old system."),
                    )
                )
        snapshot = read_text(ctx.lists / "shell.txt")
        if snapshot:
            mine = self._user_text(ctx, copy)
            now = shell_snapshot(ctx)
            for line in snapshot.splitlines():
                m = _ALIAS.match(line)
                if not m:
                    continue
                name, value = m.group(1), m.group(2)
                if re.search(rf"alias\s+{re.escape(name)}=", mine) or line in now:
                    continue
                if not self._alias_works(ctx, value):
                    continue
                section.add(
                    Item(
                        f"alias:{name}",
                        _("Alias {name} that the old system gave you").format(name=name),
                        None,
                        Default.ON,
                        line,
                    )
                )
            tools_old = {line[4:] for line in snapshot.splitlines() if line.startswith("@@S ")}
            tools_now = {line[4:] for line in now.splitlines() if line.startswith("@@S ")}
            for tool in sorted(tools_old - tools_now):
                if re.search(rf"{tool} (init|hook)|{tool} --bash", mine):
                    continue
                section.add(
                    Item(
                        f"init:{tool}",
                        _("Turn on {tool} in the terminal, as on the old system").format(tool=tool),
                        None,
                        Default.ON,
                        _("It was enabled by the distribution, not by your files."),
                    )
                )
        return section if section.items else None

    def _alias_works(self, ctx: RunContext, value: str) -> bool:
        for path in re.findall(r"/[A-Za-z0-9._/-]+", value):
            if not Path(path).exists():
                return False
        try:
            words = shlex.split(value.strip("'\"") if value.startswith("'") else value)
        except ValueError:
            return False
        return not words or words[0].startswith("/") or bool(ctx.runner.which(words[0]))

    def restore_run(self, ctx: RunContext, items: list[str], copy: CopyReader) -> None:
        src = copy.manifest.get("source") or {}
        origin = _("Brought from the old system ({distro})").format(distro=src.get("distro_name", "?"))
        snapshot = read_text(ctx.lists / "shell.txt")
        extra_bash, extra_fish = [], []
        for item in items:
            kind, _sep, name = item.partition(":")
            if kind == "alias":
                line = next((x for x in snapshot.splitlines() if x.startswith(f"alias {name}=")), "")
                if line:
                    extra_bash.append(line)
                    if "$(" not in line and "${" not in line:
                        extra_fish.append(line)
            elif kind == "init":
                extra_bash.append(INIT.get((name, "bash"), ""))
                extra_fish.append(INIT.get((name, "fish"), ""))
        for item in items:
            if not item.startswith("merge:"):
                continue
            rel = item[6:]
            self._merge(ctx, copy, rel, origin, extra_bash if rel == ".bashrc" else [])
            if rel == ".bashrc":
                extra_bash = []
        extra_bash = [x for x in extra_bash if x]
        if extra_bash:
            if ctx.dry_run:
                ctx.events.ok(_("Aliases and terminal tools added to ~/.bashrc"))
            else:
                bashrc = ctx.home / ".bashrc"
                existing = [line for line in _block_of(bashrc) if not line.startswith("# ")]
                write_block(bashrc, "\n".join(existing + extra_bash), origin)
                ctx.events.ok(_("Aliases and terminal tools added to ~/.bashrc"))
        self._port_to_fish(ctx, copy, [x for x in extra_fish if x])

    def _merge(self, ctx: RunContext, copy: CopyReader, rel: str, origin: str, extra: list[str]) -> None:
        old = self._old_file(ctx, copy, rel)
        if old is None:
            return
        replaced = ctx.backup_dir / rel
        here = ctx.home / rel
        if replaced.is_file():
            new = read_text(replaced)
        elif here.is_file() and read_text(here) != old:
            new = read_text(here)
            if not ctx.dry_run:
                replaced.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(here, replaced)
        else:
            return
        base = read_text(ctx.lists / "skel" / rel) or new
        additions = drop_missing_sources(strip_block(added_lines(base, old)))
        text = "\n".join(additions)
        if not rel.endswith(".fish") and not _bash_ok(ctx, text):
            # Lines taken out of a block (if, for...) do not stand alone: use the whole old file instead.
            additions = drop_missing_sources(strip_block(old.splitlines()))
            text = "\n".join(additions)
            if not _bash_ok(ctx, text):
                ctx.events.warning(
                    _("~/{file}: the files could not be merged, your complete version stays").format(file=rel)
                )
                return
        count = sum(1 for line in additions if line.strip())
        if ctx.dry_run:
            ctx.events.ok(
                _("~/{file}: keep the one of {distro} and add {n} of your lines").format(
                    file=rel, distro=ctx.system.distro_name, n=count
                )
            )
            return
        here.write_text(new, encoding="utf-8")
        write_block(here, "\n".join([*additions, *extra]), origin)
        ctx.events.ok(
            _("~/{file}: the one of {distro} with your lines at the end (your complete version is in the copy)").format(
                file=rel, distro=ctx.system.distro_name
            )
        )

    def _port_to_fish(self, ctx: RunContext, copy: CopyReader, extra_fish: list[str]) -> None:
        src = copy.manifest.get("source") or {}
        old_shell = Path(src.get("login_shell", "")).name
        plan = ctx.state.get("plan")
        final = old_shell if plan is not None and plan.has("system", "shell") else Path(ctx.system.login_shell).name
        if old_shell != "bash" or final != "fish":
            return
        lines = []
        for rel in (".bashrc", ".bash_aliases"):
            for line in (self._old_file(ctx, copy, rel) or "").splitlines():
                s = line.strip()
                if re.match(r"^(alias [A-Za-z0-9_.-]+=|export [A-Za-z_][A-Za-z0-9_]*=)", s) and not re.search(
                    r"\$\{|`|&&|\|\||\[\[", s
                ):
                    lines.append(s)
        lines += extra_fish
        if not lines:
            return
        if not ctx.dry_run:
            dest = ctx.home / ".config/fish/conf.d/distrohopper.fish"
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(
                "# Aliases and variables brought from bash on the old system (DistroHOPper).\n"
                + "\n".join(lines)
                + "\n",
                encoding="utf-8",
            )
        ctx.events.ok(_("Bash aliases and variables copied for fish (~/.config/fish/conf.d/distrohopper.fish)"))


def _block_of(path: Path) -> list[str]:
    out, inside = [], False
    for line in read_text(path).splitlines():
        if line.startswith(STARTS):
            inside = True
        elif line.startswith(ENDS):
            inside = False
        elif inside:
            out.append(line)
    return out


MODULES = [ShellModule()]
