from __future__ import annotations

import os
import time
from pathlib import Path

from distrohopper.core import i18n, tomlio
from distrohopper.core.files import dir_size, parse_env_file
from distrohopper.core.model import Default, Inventory, Item, Plan, Section
from distrohopper.core.patterns import Matcher, rsync_rules, to_restic
from distrohopper.core.settings import Job, JobStore, Retention
from distrohopper.knowledge import KnowledgeBase
from distrohopper.storage.merge import merge_tree
from distrohopper.storage.target import Target


def test_po_parser_handles_plurals_fuzzy_and_multiline():
    text = """
msgid ""
msgstr "Content-Type: text/plain; charset=UTF-8\\n"

msgid "Save"
msgstr "Salva"

#, fuzzy
msgid "Old"
msgstr "Vecchio"

msgid "{n} file"
msgid_plural "{n} files"
msgstr[0] "{n} file"
msgstr[1] "{n} file"

msgid "Long "
"text"
msgstr "Testo "
"lungo"
"""
    cat = i18n.parse_po(text)
    assert cat["Save"] == "Salva"
    assert "Old" not in cat
    assert cat["{n} file"] == ["{n} file", "{n} file"]
    assert cat["Long text"] == "Testo lungo"


def test_detect_language():
    assert i18n.detect_language({"LANG": "it_IT.UTF-8"}) == "it"
    assert i18n.detect_language({"LANGUAGE": "de:en", "LANG": "it_IT.UTF-8"}) == "de"
    assert i18n.detect_language({"LANG": "C"}) == "en"


def test_matcher_follows_rsync_rules():
    m = Matcher(["/.local/share/Steam/", "Cache/", "Singleton*", "firefox/*/lock", "**/node_modules/"])
    assert m.excluded(".local/share/Steam", True)
    assert not m.excluded("x/.local/share/Steam", True)  # anchored
    assert m.excluded(".config/app/Cache", True)
    assert not m.excluded(".config/app/Cache", False)  # folders only
    assert m.excluded(".config/chromium/SingletonLock", False)
    assert m.excluded(".mozilla/firefox/abc.default/lock", False)
    assert m.excluded("src/proj/node_modules", True)


def test_restic_patterns_are_anchored_to_the_source():
    assert to_restic(["/.cache/", "Cache/"], "/home/u") == ["/home/u/.cache", "/home/u/**/Cache"]


def test_rsync_rules_copy_only_the_roots():
    rules = rsync_rules([".config/foo", ".bashrc"], ["Cache/"])
    assert rules[0] == "- Cache/"
    assert "+ /.config/foo/***" in rules and "+ /.bashrc" in rules
    assert "+ /.config/" in rules and "- /.config/*" in rules
    assert rules[-1] == "- /*"
    assert rules.index("+ /.config/foo/***") < rules.index("- /.config/*")


def test_env_file_is_parsed_not_executed(tmp_path):
    marker = tmp_path / "pwned"
    text = f"SRC_HOST=pc\nSRC_NOME='Fedora Linux 43'\ntouch {marker}\n$(touch {marker})\nDATA=12/12/2026\\ 10:00\n"
    env = parse_env_file(text)
    assert env["SRC_HOST"] == "pc"
    assert env["SRC_NOME"] == "Fedora Linux 43"
    assert env["DATA"] == "12/12/2026 10:00"
    assert not marker.exists()


def test_plan_remembers_previous_choices():
    inv = Inventory(
        "export",
        sections=[
            Section(
                "config",
                "Settings",
                "",
                items=[Item("a", "A"), Item("b", "B", default=Default.OFF), Item("i", "I", default=Default.INFO)],
            ),
            Section("games", "Games", "", items=[Item("steam", "Steam")]),
        ],
    )
    plan = Plan.from_inventory(inv)
    assert plan.items("config") == ["a"] and plan.items("games") == ["steam"]
    plan.select("config", "a", False)
    plan.select("config", "b", True)
    plan.select("games", "steam", False)
    inv.sections[0].items.append(Item("new", "New"))
    again = Plan.from_inventory(inv, plan)
    assert set(again.items("config")) == {"b", "new"}
    assert again.items("games") == []
    assert Plan.from_dict(again.to_dict()).to_dict() == again.to_dict()


def test_toml_roundtrip_of_a_job(tmp_path):
    from distrohopper.core.paths import AppPaths

    paths = AppPaths.from_env({}, home=tmp_path)
    store = JobStore(paths)
    plan = Plan("export", selected={"config": ["_rest", ".mozilla"]}, excluded={"games": ["steam"]})
    job = Job(
        id=Job.new_id("Disco esterno"),
        name="Disco esterno",
        target="/run/media/u/Disk",
        plan=plan,
        retention=Retention(last=2, daily=5, weekly=0, monthly=1),
    )
    store.save(job)
    loaded = store.get(job.id)
    assert loaded is not None
    assert loaded.plan.selected == plan.selected and loaded.plan.excluded == plan.excluded
    assert loaded.retention.args() == ["--keep-last", "2", "--keep-daily", "5", "--keep-monthly", "1"]
    assert tomlio.loads(tomlio.dumps({"a": 'x"y', "b": [1, 2], "c": {"d": True}})) == {
        "a": 'x"y',
        "b": [1, 2],
        "c": {"d": True},
    }


def test_targets():
    t = Target.parse("ssh://me@nas.local:2222/srv/copie")
    assert (t.user, t.host, t.port, t.path) == ("me", "nas.local", 2222, "/srv/copie")
    assert t.restic_url() == "sftp://me@nas.local:2222//srv/copie"
    t2 = Target.parse("me@nas:/srv/x")
    assert t2.restic_url() == "sftp:me@nas:/srv/x" and t2.rsync_path("data") == "me@nas:/srv/x/data"
    assert Target.parse("/run/media/u/Disk").remote is False


def test_knowledge_base_maps_packages_and_tools(tmp_path):
    kb = KnowledgeBase.load(None)
    assert kb.map_package("fedora", "arch", "golang") == "go"
    assert kb.map_package("arch", "debian", "go") == "golang-go"
    assert kb.map_package("fedora", "arch", "htop") == "htop"
    assert kb.tool_package("gpg", "suse") == "gpg2"
    user = tmp_path / "kb"
    user.mkdir()
    (user / "packages.toml").write_text('[[package]]\nfedora = "golang"\narch = "go-custom"\n')
    assert KnowledgeBase.load(user).map_package("fedora", "arch", "golang") == "go-custom"


def _tree(root: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)


def test_merge_tree_moves_replaced_files_aside(tmp_path):
    src, home, backup = tmp_path / "src", tmp_path / "home", tmp_path / "backup"
    _tree(src, {".config/app/a.conf": "new", ".config/app/Cache/x": "junk", ".config/new.conf": "n", ".bashrc": "mine"})
    _tree(home, {".config/app/a.conf": "old", ".config/keep.conf": "k"})
    week_ago = time.time() - 7 * 86400  # same size: only the date tells them apart, as for rsync
    os.utime(home / ".config/app/a.conf", (week_ago, week_ago))
    os.symlink("a.conf", src / ".config/app/link")
    preview = merge_tree(
        src, home, [".config", ".bashrc"], backup_dir=backup, excludes=Matcher(["Cache/"]), dry_run=True
    )
    assert (preview.files, preview.replaced) == (4, 1)
    assert (home / ".config/app/a.conf").read_text() == "old"
    res = merge_tree(src, home, [".config", ".bashrc"], backup_dir=backup, excludes=Matcher(["Cache/"]))
    assert res.files == 4 and res.replaced == 1
    assert (home / ".config/app/a.conf").read_text() == "new"
    assert (backup / ".config/app/a.conf").read_text() == "old"
    assert (home / ".config/keep.conf").read_text() == "k"
    assert not (home / ".config/app/Cache").exists()
    assert os.readlink(home / ".config/app/link") == "a.conf"


def test_merge_tree_follows_links_to_other_disks(tmp_path):
    src, home, other = tmp_path / "src", tmp_path / "home", tmp_path / "other"
    _tree(src, {"Games/save.dat": "s"})
    other.mkdir()
    home.mkdir()
    os.symlink(other, home / "Games")
    merge_tree(src, home, ["Games"], backup_dir=tmp_path / "b")
    assert (home / "Games").is_symlink()
    assert (other / "save.dat").read_text() == "s"


def test_merge_tree_skips_identical_files(tmp_path):
    src, home = tmp_path / "src", tmp_path / "home"
    _tree(src, {"f": "same"})
    _tree(home, {"f": "same"})
    t = time.time() - 100
    os.utime(src / "f", (t, t))
    os.utime(home / "f", (t, t))
    assert merge_tree(src, home, None, backup_dir=tmp_path / "b").files == 0


def test_dir_size_skips_named_folders(tmp_path):
    _tree(tmp_path, {"a/x": "12345", "a/Cache/y": "1234567890"})
    assert dir_size(tmp_path / "a", frozenset({"Cache"})) < dir_size(tmp_path / "a")


def test_remembered_choices_round_trip(tmp_path):
    from distrohopper.core.choices import Choices
    from distrohopper.core.model import Default, Inventory, Item, Plan, Section
    from distrohopper.core.paths import AppPaths

    paths = AppPaths.from_env({}, home=tmp_path).ensure()
    inv = Inventory(
        "export", sections=[Section("docs", "Docs", "", items=[Item("a", "A"), Item("b", "B", None, Default.ON)])]
    )
    choices = Choices(paths)
    assert choices.load("export") is None
    plan = Plan("export")
    plan.select("docs", "a", False)
    plan.select("docs", "b", True)
    plan.select("gone", "x", True)
    choices.save("export", plan)
    again = Choices(paths).load("export")
    assert again is not None and Choices(paths).load("restore") is None
    fresh = Plan.from_inventory(inv, again)
    assert not fresh.has("docs", "a") and fresh.has("docs", "b")
    # a later save keeps sections that were not offered this time
    other = Plan("export")
    other.select("docs", "a", True)
    choices.save("export", other)
    merged = choices.load("export")
    assert merged.has("docs", "a") and merged.has("gone", "x")
    choices.forget("export")
    assert choices.load("export") is None
    choices.forget("export")  # nothing left: no error


def test_remembered_choices_ignore_a_damaged_file(tmp_path):
    from distrohopper.core.choices import Choices
    from distrohopper.core.paths import AppPaths

    choices = Choices(AppPaths.from_env({}, home=tmp_path).ensure())
    choices.file.write_text("{not json", encoding="utf-8")
    assert choices.load("export") is None
    choices.file.write_text('{"export": ["no"], "restore": {"selected": 3}}', encoding="utf-8")
    assert choices.load("export") is None and choices.load("restore") is None
