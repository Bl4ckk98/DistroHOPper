"""Terminal and shell: merging .bashrc and friends, aliases and tools the old distribution enabled."""

from __future__ import annotations

import difflib
import re
import shlex
import shutil
from pathlib import Path

from distrohopper.core.i18n import _, ngettext
from distrohopper.core.model import ALT, Default, Group, Item, Section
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


def old_shell_file(ctx: RunContext, copy: CopyReader, rel: str) -> str | None:
    """The text of ~/<rel> in the copy, or None if the copy does not have it."""
    dest = ctx.user_tmp("shell") / rel.replace("/", "_")
    return read_text(dest) if copy.get_file("config", rel, dest) else None


def shell_files_to_merge(ctx: RunContext, copy: CopyReader) -> dict[str, str]:
    """{file: old text} of the shell files that this section offers to merge.

    Only when the copy comes from another distribution and the file there differs from the one here:
    each distribution writes its own defaults in these files. The settings section leaves them out,
    so each file is offered in one place only.
    """
    src = copy.manifest.get("source") or {}
    if not copy.has_tree("config") or src.get("distro_id") == ctx.system.distro_id:
        return {}
    out = {}
    for rel in SHELL_FILES:
        here = ctx.home / rel
        if not here.is_file():
            continue
        old = old_shell_file(ctx, copy, rel)
        if old is not None and old != read_text(here):
            out[rel] = old
    return out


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


# ---------------------------------------------------------------- bash to fish

# Tools started with eval "$(tool ... bash ...)": fish runs "tool ... fish | source" instead.
_FISH_INIT_TOOLS = {
    "starship",
    "zoxide",
    "atuin",
    "direnv",
    "fzf",
    "mise",
    "rtx",
    "fnm",
    "thefuck",
    "brew",
    "oh-my-posh",
}
_EVAL = re.compile(r"""^(?:.*(?:&&|;)\s*)?eval\s+["']?\$\((?P<cmd>[^)]*)\)["']?\s*$""")
_ASSIGN = re.compile(r"^(?:export\s+)?(?P<name>[A-Za-z_][A-Za-z0-9_]*)=(?P<value>.*)$")
_EXPORT_ONLY = re.compile(r"^export\s+(?P<names>[A-Za-z_][A-Za-z0-9_]*(?:\s+[A-Za-z_][A-Za-z0-9_]*)*)\s*$")
_ONE_LINE_FUNCTION = re.compile(
    r"^(?:function\s+)?(?P<name>[A-Za-z_][A-Za-z0-9_.-]*)\s*(?:\(\))?\s*\{\s*(?P<body>.+?);?\s*\}\s*$"
)
# bash settings that mean nothing to fish: dropped without a word.
_BASH_ONLY = re.compile(
    r"^(shopt|set\s+-o|set\s+\+o|bind|complete|stty|"
    r"(export\s+)?(PS[1-4]|PROMPT_COMMAND|PROMPT_DIRTRIM|HIST[A-Z]*|BASH_[A-Z_]*)=|"
    r"\[\[?\s*-z\s+\"?\$PS1\"?\s*\]\]?\s*&&\s*return|\[\[\s*\$-\s*!=\s*\*i\*\s*\]\]\s*&&\s*return)"
)
_BLOCK_OPEN = re.compile(r"^(if|for|while|until|case|select)\b|\{\s*$|\(\)\s*$")
_BLOCK_CLOSE = re.compile(r"^(fi|done|esac|\})\b")


def _fish_value(value: str) -> str | None:
    """A bash value for fish, or None when it uses what fish has no equivalent for."""
    if "`" in value or "$((" in value or re.search(r"\$\{[^}]*[:#%/]", value):
        return None
    return re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", r"{$\1}", value)


def _fish_path(value: str) -> str | None:
    """PATH=a:$PATH (or $PATH:a) as fish_add_path; None if it is not that simple."""
    raw = value.strip("'\"")
    parts = raw.split(":")
    if "$PATH" not in parts and "${PATH}" not in parts:
        return None
    at = parts.index("$PATH") if "$PATH" in parts else parts.index("${PATH}")
    dirs = [p for p in parts if p not in ("$PATH", "${PATH}")]
    if not dirs or any(_fish_value(d) is None for d in dirs):
        return None
    words = " ".join(_fish_value(d) for d in dirs)
    return f"fish_add_path --global --path {'--append ' if at == 0 else ''}{words}"


def bash_to_fish(lines: list[str]) -> tuple[list[str], list[str]]:
    """(fish lines, bash lines to fix by hand) for lines of a ~/.bashrc."""
    out: list[str] = []
    manual: list[str] = []
    depth = 0
    for raw in lines:
        line = raw.strip()
        if depth:
            manual.append(raw)
            if _BLOCK_CLOSE.match(line):
                depth -= 1
            elif _BLOCK_OPEN.search(line) and not line.rstrip(";").endswith(("fi", "done", "esac", "}")):
                depth += 1
            continue
        if not line or line.startswith("#") or _BASH_ONLY.match(line):
            continue
        if re.fullmatch(r"umask\s+[0-7]{3,4}", line):
            out.append(line)
            continue
        if re.fullmatch(r"""(?:\.|source)\s+["']?(?:\$HOME|~)/\.cargo/env["']?""", line):
            out.append("test -f ~/.cargo/env.fish; and source ~/.cargo/env.fish")
            continue
        if line.startswith("alias "):
            if "`" in line:
                manual.append(raw)
            else:
                out.append(line)
            continue
        m = _EVAL.match(line)
        if m:
            words = m.group("cmd").split()
            tool = Path(words[0]).name if words else ""
            if tool in _FISH_INIT_TOOLS:
                args = ["fish" if w in ("bash", "--bash") and tool != "fzf" else w for w in words[1:]]
                if tool == "fzf":
                    args = ["--fish"]
                elif tool == "brew" and args == ["shellenv"]:
                    args = ["shellenv", "fish"]
                cmd = shlex.join([words[0], *args])
                guard = f"test -x {words[0]}" if "/" in words[0] else f"type -q {tool}"
                out.append(f"{guard}; and {cmd} | source")
            else:
                manual.append(raw)
            continue
        m = _ASSIGN.match(line)
        if m and not re.search(r"\s(&&|\|\||;)\s", line):
            name, value = m.group("name"), m.group("value")
            if name == "PATH":
                fish = _fish_path(value)
            else:
                v = _fish_value(value)
                fish = f"set -gx {name} {v}" if v is not None else None
            if fish:
                out.append(fish)
            else:
                manual.append(raw)
            continue
        m = _EXPORT_ONLY.match(line)
        if m:
            out += [f"set -gx {n} ${n}" for n in m.group("names").split() if n != "PATH"]
            continue
        m = _ONE_LINE_FUNCTION.match(line)
        if m and not re.search(r"`|\[\[|\$\{|\$\(\(", m.group("body")):
            body = m.group("body").replace('"$@"', "$argv").replace("$@", "$argv")
            body = re.sub(r'"\$([1-9])"', r"$argv[\1]", body)
            body = re.sub(r"\$([1-9])", r"$argv[\1]", body)
            out.append(f"function {m.group('name')}; {body}; end")
            continue
        if _BLOCK_OPEN.search(line) and not _BLOCK_CLOSE.search(line.split(";")[-1].strip() or "x"):
            depth = 1
        manual.append(raw)
    return out, manual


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
        return old_shell_file(ctx, copy, rel)

    def _user_text(self, ctx: RunContext, copy: CopyReader) -> str:
        return "\n".join(
            t
            for rel in (".bashrc", ".bash_aliases", ".bash_profile", ".profile")
            if (t := self._old_file(ctx, copy, rel))
        )

    def restore_inventory(self, ctx: RunContext, copy: CopyReader) -> Section | None:
        section = self.section()
        for rel, old in shell_files_to_merge(ctx, copy).items():
            here = ctx.home / rel
            base = read_text(ctx.lists / "skel" / rel) or read_text(here)
            n = sum(1 for line in added_lines(base, old) if line.strip())
            choice = _(
                "Two ways to bring back ~/{file}: merged with the one of this system, or the old one as it was. "
                "Only one is used: ticking one unticks the other. With neither, the file of this system stays "
                "as it is."
            ).format(file=rel)
            section.add(
                Item(
                    f"merge:{rel}",
                    _("~/{file}: keep the one of this system and add your {n} lines").format(file=rel, n=n),
                    None,
                    Default.ON,
                    _(
                        "Your lines go at the end of the file, in a block marked DistroHOPper. Lines that load "
                        "files missing here (like /etc/bashrc, which only some distributions have) are left out."
                    ),
                    {ALT: f"{self.id}/old:{rel}", "via": _("merged with the one of this system"), "alt_note": choice},
                )
            )
            section.add(
                Item(
                    f"old:{rel}",
                    _("~/{file}: use the one of the old system as it was").format(file=rel),
                    None,
                    Default.OFF,
                    _(
                        "The whole file of the old system takes the place of this one, including what its "
                        "distribution had written there. The file of this system is kept with the replaced files."
                    ),
                    {ALT: f"{self.id}/merge:{rel}", "via": _("the old one as it was"), "alt_note": choice},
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
                        _("Short command {name} that the old system gave you in the terminal (alias)").format(
                            name=name
                        ),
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
        port = self._fish_port(ctx, copy)
        if port is not None and (port[0] or port[1]):
            converted, manual = port
            note = _(
                "Here the terminal uses fish, which does not read ~/.bashrc. Aliases, variables, folders added to "
                "PATH and the start of tools like starship or zoxide are written for fish in "
                "~/.config/fish/conf.d/distrohopper.fish."
            )
            if manual:
                note += " " + ngettext(
                    "{n} line cannot be converted: it is listed at the end of that file, to rewrite by hand.",
                    "{n} lines cannot be converted: they are listed at the end of that file, to rewrite by hand.",
                    len(manual),
                ).format(n=len(manual))
            section.add(
                Item(
                    "fish:bashrc",
                    _("Use your ~/.bashrc settings in fish too ({n} lines)").format(n=len(converted)),
                    None,
                    Default.ON,
                    note,
                )
            )
        return section if section.items else None

    def _fish_port(self, ctx: RunContext, copy: CopyReader) -> tuple[list[str], list[str]] | None:
        """(fish lines, lines to rewrite by hand) of your bash settings, when bash was the shell and fish is now."""
        src = copy.manifest.get("source") or {}
        if Path(src.get("login_shell", "")).name != "bash" or Path(ctx.system.login_shell).name != "fish":
            return None
        lines: list[str] = []
        for rel in (".bashrc", ".bash_aliases"):
            old = self._old_file(ctx, copy, rel)
            if old is None:
                continue
            base = read_text(ctx.lists / "skel" / rel)
            lines += strip_block(added_lines(base, old) if base else old.splitlines())
        return bash_to_fish(lines)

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
            if item.startswith("old:"):
                self._put_old(ctx, copy, item[4:])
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
        self._write_fish(ctx, copy, "fish:bashrc" in items, [x for x in extra_fish if x])

    def _put_old(self, ctx: RunContext, copy: CopyReader, rel: str) -> None:
        """The file of the old system as it was; the one of this system goes with the replaced files."""
        old = self._old_file(ctx, copy, rel)
        here = ctx.home / rel
        if old is None or (here.is_file() and read_text(here) == old):
            return
        if not ctx.dry_run:
            replaced = ctx.backup_dir / rel
            if here.is_file() and not replaced.exists():
                replaced.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(here, replaced)
            here.parent.mkdir(parents=True, exist_ok=True)
            here.write_text(old, encoding="utf-8")
        ctx.events.ok(_("~/{file}: the one of the old system, as it was").format(file=rel))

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

    def _write_fish(self, ctx: RunContext, copy: CopyReader, port: bool, extra_fish: list[str]) -> None:
        src = copy.manifest.get("source") or {}
        old_shell = Path(src.get("login_shell", "")).name
        plan = ctx.state.get("plan")
        final = old_shell if plan is not None and plan.has("system", "shell") else Path(ctx.system.login_shell).name
        converted, manual = (self._fish_port(ctx, copy) or ([], [])) if port else ([], [])
        if final != "fish" and not converted and not manual:
            return
        lines = converted + [x for x in extra_fish if x not in converted]
        if not lines and not manual:
            return
        text = "# " + _("Brought from bash on the old system by DistroHOPper: fish reads this file at every start.")
        text += "\n" + "\n".join(lines) + "\n"
        if manual:
            text += "\n# " + _("Lines of ~/.bashrc to rewrite by hand for fish:") + "\n"
            text += "\n".join(f"# {line}" for line in manual) + "\n"
        if not ctx.dry_run:
            dest = ctx.home / ".config/fish/conf.d/distrohopper.fish"
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(text, encoding="utf-8")
        ctx.events.ok(_("Your bash settings written for fish (~/.config/fish/conf.d/distrohopper.fish)"))
        if manual:
            ctx.events.manual(
                ngettext(
                    "{n} line of ~/.bashrc could not be converted for fish: it is at the end of "
                    "~/.config/fish/conf.d/distrohopper.fish, to rewrite by hand.",
                    "{n} lines of ~/.bashrc could not be converted for fish: they are at the end of "
                    "~/.config/fish/conf.d/distrohopper.fish, to rewrite by hand.",
                    len(manual),
                ).format(n=len(manual))
            )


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
